# -*- coding: utf-8 -*-
"""
EW Mashrafi — Extended Web Panel Features
(Queue Scheduler, 1-Device Lock, No-Logout, Unlimited/VIP, Advanced Coupons, Live Settings)
"""

import asyncio
import hashlib
import json
import os
import secrets
import time
import aiohttp.web

_NS = {}
_QUEUE_ITEMS = []
_QUEUE_LOCK = asyncio.Lock()
_MONITOR_STARTED = False

DEFAULT_SETTINGS = {
    "brand_name": "EW Mashrafi",
    "telegram_handle": "@ewmashrafi2",
    "telegram_url": "https://t.me/ewmashrafi2",
    "initial_credits": 12,
    "queue_limit": 2,
    "batch_matches": 20,
    "prestart_remaining": 5,
}


def _dir():
    return _NS.get("CURRENT_DIR") or os.path.dirname(os.path.abspath(__file__))


def _settings_file():
    return os.path.join(_dir(), "site_settings.json")


def _devices_lock_file():
    return os.path.join(_dir(), "device_owners.json")


def load_settings() -> dict:
    p = _settings_file()
    data = dict(DEFAULT_SETTINGS)
    if os.path.exists(p):
        try:
            with open(p, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                data.update(raw)
        except Exception:
            pass
    return data


def save_settings(data: dict) -> dict:
    cur = load_settings()
    cur.update(data)
    with open(_settings_file(), "w", encoding="utf-8") as f:
        json.dump(cur, f, indent=2)
    return cur


def load_device_owners() -> dict:
    p = _devices_lock_file()
    if os.path.exists(p):
        try:
            with open(p, "r", encoding="utf-8") as f:
                d = json.load(f)
                return d if isinstance(d, dict) else {}
        except Exception:
            pass
    return {}


def save_device_owners(data: dict):
    with open(_devices_lock_file(), "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def _hash_pw(pw: str) -> str:
    return hashlib.sha256(str(pw).encode()).hexdigest()


def _admin_pw() -> str:
    return os.environ.get("ADMIN_PASSWORD") or "ewx2011"


def _is_admin_req(request) -> bool:
    s = _NS["_current_user"](request)
    return bool(s and s.get("is_admin"))


# ==================== LAUNCH & QUEUE MONITOR ====================
async def _launch_job_now(job: dict):
    job["status"] = "ACTIVE"
    job["started_at"] = time.time()
    create_fn = _NS["create_four_accounts"]
    asyncio.create_task(
        create_fn(
            job["region"],
            job["guild_id"],
            job["count"],
            "EW",
            owner_username=job["username"],
            launch_id=job["id"],
        )
    )


async def _queue_monitor_loop():
    bot_state = _NS["bot_state"]
    load_teams = _NS["load_all_team_files"]
    while True:
        try:
            await asyncio.sleep(3.0)
            settings = load_settings()
            limit = int(settings.get("queue_limit", 2) or 0)
            prestart_rem = int(settings.get("prestart_remaining", 5) or 5)

            teams = load_teams()
            teams_by_gid = {str(t.get("group_id", "")): t for t in teams}

            async with _QUEUE_LOCK:
                now = time.time()
                for job in _QUEUE_ITEMS:
                    if job["status"] != "ACTIVE":
                        continue
                    gid = job["id"]
                    t = teams_by_gid.get(gid)
                    if t:
                        played = 0
                        for a in t.get("accounts", []):
                            live = bot_state.get_account(a.get("uid")) or bot_state.get_account(a.get("account_id"))
                            mp = int(live.get("matches_played", live.get("matches", 0)) or 0)
                            if mp > played:
                                played = mp
                        job["matches_done"] = played
                        rem = job["batch_target"] - played
                        if rem <= prestart_rem and not job["prestarted_next"]:
                            job["prestarted_next"] = True
                        if played >= job["batch_target"]:
                            job["status"] = "COMPLETED"
                            for a in t.get("accounts", []):
                                try:
                                    bot_state.toggle_pause(str(a.get("uid")), True)
                                except Exception:
                                    pass
                    elif job.get("started_at") and (now - job["started_at"]) > 45:
                        # Group file was deleted -> free slot
                        job["status"] = "COMPLETED"

                if limit == 0:
                    for job in _QUEUE_ITEMS:
                        if job["status"] == "QUEUED":
                            await _launch_job_now(job)
                else:
                    # Active normal slots that haven't reached the pre-start threshold yet
                    occupying = [
                        q for q in _QUEUE_ITEMS
                        if q["status"] == "ACTIVE" and not q.get("bypass") and not q.get("prestarted_next")
                    ]
                    free_slots = max(0, limit - len(occupying))
                    for job in _QUEUE_ITEMS:
                        if free_slots <= 0:
                            break
                        if job["status"] == "QUEUED":
                            await _launch_job_now(job)
                            free_slots -= 1

                # Keep active + queued + recent completed
                if len(_QUEUE_ITEMS) > 200:
                    _QUEUE_ITEMS[:] = [q for q in _QUEUE_ITEMS if q["status"] in ("ACTIVE", "QUEUED")][-200:]
        except asyncio.CancelledError:
            break
        except Exception:
            await asyncio.sleep(3.0)


async def _on_startup(app):
    global _MONITOR_STARTED
    if not _MONITOR_STARTED:
        _MONITOR_STARTED = True
        asyncio.create_task(_queue_monitor_loop())


# ==================== PATCHED HANDLERS ====================
async def ext_api_register(request):
    body = await request.json()
    u = str(body.get("username", "")).strip().lower()
    p = str(body.get("password", "")).strip()
    dev_id = str(body.get("device_id") or request.headers.get("X-Device-Id") or "").strip()

    if not u or len(u) < 3 or len(p) < 4 or u in ("admin", "__admin__"):
        return aiohttp.web.json_response({"ok": False, "error": "Invalid username (min 3) or password (min 4)"})
    if not dev_id:
        return aiohttp.web.json_response({"ok": False, "error": "Device ID required"})

    users = _NS["load_users"]()
    if u in users:
        return aiohttp.web.json_response({"ok": False, "error": "Username already exists"})

    owners = load_device_owners()
    if dev_id in owners and owners[dev_id] != u:
        return aiohttp.web.json_response({
            "ok": False,
            "error": f"1 Device = 1 Account! This device already registered @{owners[dev_id]}."
        })

    settings = load_settings()
    users[u] = {
        "password": _hash_pw(p),
        "is_admin": False,
        "credits": int(settings.get("initial_credits", 12)),
        "unlimited": False,
        "bypass_queue": False,
        "banned": False,
        "device_id": dev_id,
        "guilds": [],
        "created": time.time(),
    }
    _NS["save_users"](users)
    owners[dev_id] = u
    save_device_owners(owners)
    return aiohttp.web.json_response({"ok": True})


async def ext_api_login(request):
    body = await request.json()
    u = str(body.get("username", "")).strip().lower()
    p = str(body.get("password", "")).strip()
    dev_id = str(body.get("device_id") or request.headers.get("X-Device-Id") or "").strip()

    users = _NS["load_users"]()
    user_rec = users.get(u)
    if not user_rec or user_rec.get("password") != _hash_pw(p):
        return aiohttp.web.json_response({"ok": False, "error": "Invalid credentials"})
    if user_rec.get("banned"):
        return aiohttp.web.json_response({"ok": False, "error": "This account is banned."})

    if not user_rec.get("is_admin") and dev_id:
        owners = load_device_owners()
        if dev_id in owners and owners[dev_id] != u:
            return aiohttp.web.json_response({
                "ok": False,
                "error": f"1 Device = 1 Account! Device belongs to @{owners[dev_id]}."
            })
        if user_rec.get("device_id") and user_rec["device_id"] != dev_id:
            return aiohttp.web.json_response({
                "ok": False,
                "error": "Account is locked to another device. Ask Admin to unlock."
            })
        if not user_rec.get("device_id"):
            user_rec["device_id"] = dev_id
            owners[dev_id] = u
            _NS["save_users"](users)
            save_device_owners(owners)

    tok = _NS["_make_session_token"]()
    _NS["_sessions"][tok] = {"username": u, "is_admin": user_rec.get("is_admin", False)}
    resp = aiohttp.web.json_response({"ok": True, "is_admin": user_rec.get("is_admin", False)})
    resp.set_cookie("session", tok, max_age=86400 * 30, httponly=True, samesite="Lax")
    return resp


async def ext_api_logout(request):
    s = _NS["_current_user"](request)
    if s and not s.get("is_admin"):
        return aiohttp.web.json_response({"ok": False, "error": "Logout is disabled for user accounts."}, status=403)
    tok = request.cookies.get("session")
    if tok and tok in _NS["_sessions"]:
        del _NS["_sessions"][tok]
    resp = aiohttp.web.json_response({"ok": True})
    resp.del_cookie("session")
    return resp


async def ext_api_me(request):
    s = _NS["_current_user"](request)
    if not s:
        return aiohttp.web.json_response({"ok": False, "error": "Not authenticated"})
    if s.get("username") == "__admin__":
        adm = _NS["load_users"]().get("admin", {})
        return aiohttp.web.json_response({
            "ok": True, "username": "__admin__", "is_admin": True,
            "credits": 999999, "unlimited": True, "bypass_queue": True,
            "guilds": adm.get("guilds", []),
        })
    users = _NS["load_users"]()
    user_rec = users.get(s["username"], {})
    if user_rec.get("banned"):
        return aiohttp.web.json_response({"ok": False, "banned": True, "error": "Account banned"})
    return aiohttp.web.json_response({
        "ok": True,
        "username": s["username"],
        "is_admin": s.get("is_admin", False),
        "credits": user_rec.get("credits", 0),
        "unlimited": bool(user_rec.get("unlimited", False)),
        "bypass_queue": bool(user_rec.get("bypass_queue", False)),
        "guilds": user_rec.get("guilds", []),
    })


async def ext_api_redeem(request):
    s = _NS["_current_user"](request)
    if not s:
        return aiohttp.web.json_response({"ok": False, "error": "Not logged in"})
    body = await request.json()
    code = str(body.get("code", "")).strip().upper()
    coupons = _NS["load_coupons"]()
    c = coupons.get(code)
    if not c:
        return aiohttp.web.json_response({"ok": False, "error": "Invalid coupon code"})
    if c.get("disabled"):
        return aiohttp.web.json_response({"ok": False, "error": "This coupon has been closed by Admin"})
    if c.get("expires_at") and time.time() > float(c["expires_at"]):
        return aiohttp.web.json_response({"ok": False, "error": "This coupon has expired"})

    used_by = c.get("used_by")
    if isinstance(used_by, str):
        used_list = [used_by]
    elif isinstance(used_by, list):
        used_list = list(used_by)
    else:
        used_list = []

    max_uses = int(c.get("max_uses", 1))
    uses_count = int(c.get("uses_count", len(used_list)))
    uname = "admin" if s["username"] == "__admin__" else s["username"]

    if uname in used_list:
        return aiohttp.web.json_response({"ok": False, "error": "You already claimed this coupon"})
    if max_uses > 0 and uses_count >= max_uses:
        return aiohttp.web.json_response({"ok": False, "error": "Coupon claim limit reached"})

    credits = int(c.get("credits", 0))
    used_list.append(uname)
    c["used_by"] = used_list
    c["uses_count"] = uses_count + 1
    c["used_at"] = time.time()
    if c.get("single_use") or (max_uses == 1):
        c["disabled"] = True
    _NS["save_coupons"](coupons)

    users = _NS["load_users"]()
    users[uname]["credits"] = int(users[uname].get("credits", 0)) + credits
    _NS["save_users"](users)
    return aiohttp.web.json_response({
        "ok": True,
        "credits_added": credits,
        "new_balance": users[uname]["credits"],
    })


async def ext_api_start_guild(request):
    s = _NS["_current_user"](request)
    if not s:
        return aiohttp.web.json_response({"ok": False, "error": "Not logged in"})
    body = await request.json()
    guild_id = str(body.get("clan_id") or body.get("guild_id", "")).strip()
    count = max(1, min(4, int(body.get("count", 4))))
    region = str(body.get("region", "BD")).upper()
    if not guild_id:
        return aiohttp.web.json_response({"ok": False, "error": "Guild / Clan ID is required"})

    users = _NS["load_users"]()
    uname = "admin" if s["username"] == "__admin__" else s["username"]
    u = users.get(uname)
    if not u and s.get("is_admin"):
        u = {
            "is_admin": True, "credits": 999999, "unlimited": True,
            "bypass_queue": True, "banned": False, "guilds": [], "created": time.time()
        }
        users[uname] = u
    if not u:
        return aiohttp.web.json_response({"ok": False, "error": "User not found"})
    if u.get("banned"):
        return aiohttp.web.json_response({"ok": False, "error": "Account banned"})

    unlimited = bool(u.get("unlimited", False))
    if not unlimited and int(u.get("credits", 0)) < count:
        return aiohttp.web.json_response({"ok": False, "error": f"Insufficient credits (Need {count})"})

    if not unlimited:
        u["credits"] = int(u.get("credits", 0)) - count

    launch_id = f"{guild_id}_{int(time.time()*1000)}_{secrets.randbelow(9000)+1000}"
    u.setdefault("guilds", []).append({
        "guild_id": guild_id,
        "clan_id": guild_id,
        "launch_id": launch_id,
        "count": count,
        "region": region,
        "at": time.time(),
    })
    _NS["save_users"](users)

    settings = load_settings()
    limit = int(settings.get("queue_limit", 2) or 0)
    bypass = bool(u.get("bypass_queue", False)) or bool(u.get("is_admin", False))
    job = {
        "id": launch_id,
        "username": uname,
        "guild_id": guild_id,
        "region": region,
        "count": count,
        "created_at": time.time(),
        "started_at": None,
        "status": "QUEUED",
        "bypass": bypass,
        "batch_target": int(settings.get("batch_matches", 20) or 20),
        "matches_done": 0,
        "prestarted_next": False,
    }

    async with _QUEUE_LOCK:
        _QUEUE_ITEMS.append(job)
        occupying = [
            q for q in _QUEUE_ITEMS
            if q["status"] == "ACTIVE" and not q.get("bypass") and not q.get("prestarted_next")
        ]
        if bypass or limit == 0 or len(occupying) < limit:
            await _launch_job_now(job)
            queued = False
            serial = 0
        else:
            queued = True
            queued_list = [q for q in _QUEUE_ITEMS if q["status"] == "QUEUED"]
            serial = len(queued_list)

    return aiohttp.web.json_response({
        "ok": True,
        "queued": queued,
        "serial": serial,
        "ahead": max(0, serial - 1),
        "launch_id": launch_id,
        "credits_left": u["credits"],
    })


async def ext_api_progress(request):
    bot_state = _NS["bot_state"]
    lid = str(request.rel_url.query.get("launch_id", "")).strip()
    jobs = getattr(bot_state, "launch_jobs", {})
    if lid and lid in jobs:
        job = jobs[lid]
        return aiohttp.web.json_response({
            "creating": job.get("creating", False),
            "create_meta": job.get("create_meta", {}),
            "create_progress": bot_state.create_progress[-50:],
        })
    return aiohttp.web.json_response({
        "creating": bot_state.creating,
        "create_meta": bot_state.create_meta,
        "create_progress": bot_state.create_progress[-50:],
    })


async def ext_api_squad_info(request):
    s = _NS["_current_user"](request)
    if not s:
        return aiohttp.web.json_response({"ok": False, "error": "Not logged in"})
    clan_id = str(request.rel_url.query.get("clan_id", "")).strip()
    group_id = str(request.rel_url.query.get("group_id", "")).strip()
    if not clan_id and not group_id:
        return aiohttp.web.json_response({"ok": False, "error": "clan_id or group_id required"})

    bot_state = _NS["bot_state"]
    token_cache = _NS["_load_token_cache"]()
    ew_nick = _NS["_REX_nick"]
    bots = []
    for t in _NS["load_all_team_files"]():
        if group_id and str(t.get("group_id", "")) != group_id:
            continue
        if not group_id and str(t.get("clan_id", "")) != clan_id:
            continue
        for a in t.get("accounts", []):
            auth_uid = str(a.get("uid", "")).strip()
            account_id = str(a.get("account_id", "")).strip()
            acc_info = bot_state.get_account(auth_uid) or bot_state.get_account(account_id)
            token = acc_info.get("token") or (token_cache.get(auth_uid) or {}).get("token") or ""
            bots.append({
                "nickname": acc_info.get("nickname") or a.get("nickname") or ew_nick(auth_uid),
                "account_id": account_id or auth_uid,
                "auth_uid": auth_uid,
                "password": str(a.get("password", "")),
                "token": token,
                "level": int(acc_info.get("level") or a.get("level") or 2),
                "region": str(acc_info.get("region") or t.get("region") or "BD"),
            })
    return aiohttp.web.json_response({"ok": True, "clan_id": clan_id, "bots": bots})


# ==================== ADMIN & EXTRA ROUTES ====================
async def ext_api_admin_login(request):
    try:
        body = await request.json()
        if str(body.get("password", "")) != _admin_pw():
            return aiohttp.web.json_response({"ok": False, "error": "Incorrect admin password"})
        token = _NS["_make_session_token"]()
        _NS["_sessions"][token] = {"username": "__admin__", "is_admin": True, "created": time.time()}
        resp = aiohttp.web.json_response({"ok": True})
        resp.set_cookie("session", token, max_age=86400, httponly=True, samesite="Lax")
        return resp
    except Exception as e:
        return aiohttp.web.json_response({"ok": False, "error": str(e)})


async def ext_api_admin_stats(request):
    if not _is_admin_req(request):
        return aiohttp.web.json_response({"ok": False, "error": "Unauthorized"})
    users = _NS["load_users"]()
    coupons = _NS["load_coupons"]()
    async with _QUEUE_LOCK:
        active_n = sum(1 for q in _QUEUE_ITEMS if q["status"] == "ACTIVE")
        queued_n = sum(1 for q in _QUEUE_ITEMS if q["status"] == "QUEUED")
    return aiohttp.web.json_response({
        "ok": True,
        "total_users": len(users),
        "total_credits": sum(int(u.get("credits", 0)) for u in users.values()),
        "total_coupons": len(coupons),
        "active_slots": active_n,
        "queued_count": queued_n,
        "total_matches": _NS["bot_state"].total_matches,
    })


async def ext_api_admin_users(request):
    if not _is_admin_req(request):
        return aiohttp.web.json_response({"ok": False, "error": "Unauthorized"})
    out = [
        {
            "username": k,
            "credits": v.get("credits", 0),
            "unlimited": bool(v.get("unlimited", False)),
            "bypass_queue": bool(v.get("bypass_queue", False)),
            "banned": bool(v.get("banned", False)),
            "device_id": v.get("device_id", ""),
            "guilds": v.get("guilds", []),
            "created": v.get("created", 0),
        }
        for k, v in _NS["load_users"]().items()
    ]
    out.sort(key=lambda x: x.get("created", 0), reverse=True)
    return aiohttp.web.json_response({"ok": True, "users": out})


async def ext_api_admin_user_update(request):
    if not _is_admin_req(request):
        return aiohttp.web.json_response({"ok": False, "error": "Unauthorized"})
    body = await request.json()
    uname = str(body.get("username", "")).strip().lower()
    action = str(body.get("action", "")).strip()
    amount = int(body.get("amount", 0) or 0)
    users = _NS["load_users"]()
    if uname not in users:
        return aiohttp.web.json_response({"ok": False, "error": "User not found"})
    u = users[uname]

    if action == "add_credits":
        u["credits"] = max(0, int(u.get("credits", 0)) + amount)
    elif action == "set_credits":
        u["credits"] = max(0, amount)
    elif action == "toggle_unlimited":
        u["unlimited"] = not bool(u.get("unlimited", False))
    elif action == "toggle_max":
        u["bypass_queue"] = not bool(u.get("bypass_queue", False))
    elif action == "toggle_ban":
        u["banned"] = not bool(u.get("banned", False))
    elif action == "unlock_device":
        dev = u.get("device_id", "")
        u["device_id"] = ""
        if dev:
            owners = load_device_owners()
            owners.pop(dev, None)
            save_device_owners(owners)
    _NS["save_users"](users)
    return aiohttp.web.json_response({"ok": True})


async def ext_api_admin_create_coupon(request):
    if not _is_admin_req(request):
        return aiohttp.web.json_response({"ok": False, "error": "Unauthorized"})
    body = await request.json()
    code = str(body.get("code", "")).strip().upper() or ("EW-" + secrets.token_hex(4).upper())
    credits = max(1, int(body.get("credits", 1)))
    max_uses = int(body.get("max_uses", 1))
    single_use = bool(body.get("single_use", False))
    exp_min = int(body.get("expire_minutes", 0) or 0)
    expires_at = (time.time() + exp_min * 60) if exp_min > 0 else None

    coupons = _NS["load_coupons"]()
    coupons[code] = {
        "credits": credits,
        "max_uses": max_uses,
        "single_use": single_use,
        "uses_count": 0,
        "used_by": [],
        "expires_at": expires_at,
        "disabled": False,
        "created": time.time(),
    }
    _NS["save_coupons"](coupons)
    return aiohttp.web.json_response({"ok": True, "code": code, "credits": credits})


async def ext_api_admin_coupon_manage(request):
    if not _is_admin_req(request):
        return aiohttp.web.json_response({"ok": False, "error": "Unauthorized"})
    body = await request.json()
    code = str(body.get("code", "")).strip().upper()
    action = str(body.get("action", "")).strip()
    coupons = _NS["load_coupons"]()
    if code not in coupons:
        return aiohttp.web.json_response({"ok": False, "error": "Coupon not found"})
    if action == "toggle":
        coupons[code]["disabled"] = not bool(coupons[code].get("disabled", False))
    elif action == "delete":
        coupons.pop(code, None)
    _NS["save_coupons"](coupons)
    return aiohttp.web.json_response({"ok": True})


async def ext_api_admin_notice_create(request):
    if not _is_admin_req(request):
        return aiohttp.web.json_response({"ok": False, "error": "Unauthorized"})
    body = await request.json()
    title = str(body.get("title", "")).strip()
    msg = str(body.get("message", "")).strip()
    link = str(body.get("link", "")).strip()
    if not title or not msg:
        return aiohttp.web.json_response({"ok": False, "error": "Title and message required"})
    notices = _NS["load_notices"]()
    notices.append({
        "id": secrets.token_hex(6),
        "title": title,
        "message": msg,
        "link": link,
        "active": True,
        "created": time.time(),
    })
    _NS["save_notices"](notices)
    return aiohttp.web.json_response({"ok": True})


async def ext_api_settings_public(request):
    s = load_settings()
    return aiohttp.web.json_response({
        "ok": True,
        "settings": {
            "brand_name": s.get("brand_name", "EW Mashrafi"),
            "telegram_handle": s.get("telegram_handle", "@ewmashrafi2"),
            "telegram_url": s.get("telegram_url", "https://t.me/ewmashrafi2"),
        },
    })


async def ext_api_admin_settings(request):
    if not _is_admin_req(request):
        return aiohttp.web.json_response({"ok": False, "error": "Unauthorized"})
    if request.method == "GET":
        return aiohttp.web.json_response({"ok": True, "settings": load_settings()})
    body = await request.json()
    saved = save_settings({
        "brand_name": str(body.get("brand_name", "EW Mashrafi")).strip() or "EW Mashrafi",
        "telegram_handle": str(body.get("telegram_handle", "@ewmashrafi2")).strip() or "@ewmashrafi2",
        "telegram_url": str(body.get("telegram_url", "https://t.me/ewmashrafi2")).strip() or "https://t.me/ewmashrafi2",
        "initial_credits": max(0, int(body.get("initial_credits", 12))),
        "queue_limit": max(0, int(body.get("queue_limit", 2))),
        "batch_matches": max(6, int(body.get("batch_matches", 20))),
        "prestart_remaining": max(1, int(body.get("prestart_remaining", 5))),
    })
    return aiohttp.web.json_response({"ok": True, "settings": saved})


async def ext_api_queue_status(request):
    s = _NS["_current_user"](request)
    if not s:
        return aiohttp.web.json_response({"ok": False, "error": "Not logged in"})
    limit = int(load_settings().get("queue_limit", 2) or 0)
    async with _QUEUE_LOCK:
        active_n = sum(1 for q in _QUEUE_ITEMS if q["status"] == "ACTIVE" and not q.get("bypass"))
        queued_all = [q for q in _QUEUE_ITEMS if q["status"] == "QUEUED"]
        my_q = []
        for idx, q in enumerate(queued_all):
            if q["username"] == s["username"]:
                my_q.append({
                    "id": q["id"],
                    "guild_id": q["guild_id"],
                    "region": q["region"],
                    "count": q["count"],
                    "serial": idx + 1,
                    "ahead": idx,
                })
    return aiohttp.web.json_response({"ok": True, "limit": limit, "active_count": active_n, "my_queued": my_q})


async def ext_api_admin_queue(request):
    if not _is_admin_req(request):
        return aiohttp.web.json_response({"ok": False, "error": "Unauthorized"})
    limit = int(load_settings().get("queue_limit", 2) or 0)
    async with _QUEUE_LOCK:
        active = [dict(q) for q in _QUEUE_ITEMS if q["status"] == "ACTIVE"]
        queued = [dict(q) for q in _QUEUE_ITEMS if q["status"] == "QUEUED"]
    return aiohttp.web.json_response({"ok": True, "limit": limit, "active": active, "queued": queued})


async def ext_api_admin_queue_action(request):
    if not _is_admin_req(request):
        return aiohttp.web.json_response({"ok": False, "error": "Unauthorized"})
    body = await request.json()
    qid = str(body.get("id", "")).strip()
    action = str(body.get("action", "")).strip()
    async with _QUEUE_LOCK:
        if action == "clear_queued":
            _QUEUE_ITEMS[:] = [q for q in _QUEUE_ITEMS if q["status"] != "QUEUED"]
        elif action == "remove":
            _QUEUE_ITEMS[:] = [q for q in _QUEUE_ITEMS if q["id"] != qid]
        elif action == "force_start":
            for q in _QUEUE_ITEMS:
                if q["id"] == qid and q["status"] == "QUEUED":
                    await _launch_job_now(q)
                    break
    return aiohttp.web.json_response({"ok": True})


async def ext_api_admin_devices(request):
    if not _is_admin_req(request):
        return aiohttp.web.json_response({"ok": False, "error": "Unauthorized"})
    owners = load_device_owners()
    devices = [{"device_id": k, "username": v} for k, v in owners.items()]
    return aiohttp.web.json_response({"ok": True, "devices": devices})


async def ext_api_admin_device_delete(request):
    if not _is_admin_req(request):
        return aiohttp.web.json_response({"ok": False, "error": "Unauthorized"})
    body = await request.json()
    dev_id = str(body.get("device_id", "")).strip()
    clear_all = bool(body.get("clear_all", False))
    owners = load_device_owners()
    users = _NS["load_users"]()
    if clear_all:
        owners = {}
        for u in users.values():
            u["device_id"] = ""
    elif dev_id:
        uname = owners.pop(dev_id, None)
        if uname and uname in users:
            users[uname]["device_id"] = ""
    save_device_owners(owners)
    _NS["save_users"](users)
    return aiohttp.web.json_response({"ok": True})


# ==================== HOOK INTO app.py ====================
def patch(ns: dict):
    global _NS
    _NS = ns
    ns["ADMIN_PASSWORD"] = _admin_pw()

    # Ensure EW nickname prefix everywhere
    def _ew_nick(uid_str):
        sup = str.maketrans("0123456789", "⁰¹²³⁴⁵⁶⁷⁸⁹")
        return "EW" + str(uid_str)[-7:].translate(sup)

    ns["_REX_nick"] = _ew_nick
    ag = ns.get("AccountGenerator")
    if ag and hasattr(ag, "generate_batch"):
        orig_gb = ag.generate_batch.__func__
        @classmethod
        def _ew_generate_batch(cls, count=4, region="BD", prefix="EW", active_mode=True, callback=None):
            pfx = "EW" if str(prefix).upper() == "REX" else prefix
            return orig_gb(cls, count=count, region=region, prefix=pfx, active_mode=active_mode, callback=callback)
        ag.generate_batch = _ew_generate_batch

    # Wrap create_four_accounts to track per-launch_id progress
    orig_c4 = ns.get("create_four_accounts")
    bot_state = ns["bot_state"]
    if not hasattr(bot_state, "launch_jobs"):
        bot_state.launch_jobs = {}

    if orig_c4:
        async def _tracked_c4(region, clan_id, count=4, password_prefix="EW", owner_username=None, launch_id=None):
            if launch_id:
                bot_state.launch_jobs[launch_id] = {
                    "creating": True,
                    "create_meta": {"step": 1, "done": 0, "total": count, "stage_text": f"Connecting to {region}..."},
                }
            res = await orig_c4(region, clan_id, count, "EW", owner_username=owner_username, launch_id=launch_id)
            if launch_id:
                bot_state.launch_jobs[launch_id] = {
                    "creating": False,
                    "create_meta": {"step": 3, "done": len(res), "total": count, "stage_text": "Ready"},
                }
            return res
        ns["create_four_accounts"] = _tracked_c4

    # Replace app.py handlers cleanly
    ns["api_register"] = ext_api_register
    ns["api_login"] = ext_api_login
    ns["api_logout"] = ext_api_logout
    ns["api_me"] = ext_api_me
    ns["api_redeem"] = ext_api_redeem
    ns["api_start_guild"] = ext_api_start_guild
    ns["api_progress"] = ext_api_progress
    ns["api_squad_info"] = ext_api_squad_info
    ns["api_admin_login"] = ext_api_admin_login
    ns["api_admin_stats"] = ext_api_admin_stats
    ns["api_admin_users"] = ext_api_admin_users
    ns["api_admin_create_coupon"] = ext_api_admin_create_coupon
    ns["api_admin_notice_create"] = ext_api_admin_notice_create


def add_extra_routes(app: aiohttp.web.Application):
    app.on_startup.append(_on_startup)
    app.router.add_get("/api/settings", ext_api_settings_public)
    app.router.add_get("/api/queue/status", ext_api_queue_status)
    app.router.add_get("/api/admin/settings", ext_api_admin_settings)
    app.router.add_post("/api/admin/settings", ext_api_admin_settings)
    app.router.add_post("/api/admin/user/update", ext_api_admin_user_update)
    app.router.add_post("/api/admin/coupon/manage", ext_api_admin_coupon_manage)
    app.router.add_get("/api/admin/queue", ext_api_admin_queue)
    app.router.add_post("/api/admin/queue/action", ext_api_admin_queue_action)
    app.router.add_get("/api/admin/devices", ext_api_admin_devices)
    app.router.add_post("/api/admin/device/delete", ext_api_admin_device_delete)