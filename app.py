"""풋살살 — 양우회 스타일 동호회 경기·라인업·순위·지난 경기·익명 티어 평가 백엔드."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import sqlite3
from datetime import datetime
from typing import Any

from flask import Flask, jsonify, render_template, request

app = Flask(__name__)

DATA_DIR = os.environ.get("DATA_DIR") or os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(DATA_DIR, "futsalsal.db")

GRADE_SCORE = {"S": 5, "A": 4, "B": 3, "C": 2, "D": 1}


def _db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def _hash_pw(pw: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), salt.encode("utf-8"), 12000).hex()


def _verify_pw(pw: str, stored: str) -> bool:
    if ":" not in stored:
        return False
    salt, digest = stored.split(":", 1)
    return secrets.compare_digest(_hash_pw(pw, salt), digest)


def _make_pw(pw: str) -> str:
    salt = secrets.token_hex(8)
    return f"{salt}:{_hash_pw(pw, salt)}"


def _score_to_tier(avg: float | None, count: int) -> str:
    if count < 3 or avg is None:
        return "PENDING"
    if avg >= 4.5:
        return "S"
    if avg >= 3.5:
        return "A"
    if avg >= 2.5:
        return "B"
    if avg >= 1.5:
        return "C"
    return "D"


def _init_db() -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    with _db() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS members (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                name TEXT NOT NULL,
                number INTEGER DEFAULT 10,
                position TEXT DEFAULT 'MF',      -- 'FW' | 'MF' | 'DF' | 'GK'
                role TEXT DEFAULT 'member',      -- 'admin' | 'member'
                status TEXT DEFAULT 'pending',   -- 'approved' | 'pending' | 'rejected'
                photo TEXT DEFAULT '',
                stat_atk INTEGER DEFAULT 70,
                stat_def INTEGER DEFAULT 70,
                stat_pas INTEGER DEFAULT 70,
                stat_sta INTEGER DEFAULT 70,
                stat_spd INTEGER DEFAULT 70,
                stat_fin INTEGER DEFAULT 70,
                goals INTEGER DEFAULT 0,
                assists INTEGER DEFAULT 0,
                apps INTEGER DEFAULT 0,
                mom_count INTEGER DEFAULT 0,
                created_at TEXT DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS sessions (
                token TEXT PRIMARY KEY,
                member_id INTEGER NOT NULL,
                created_at TEXT DEFAULT '',
                FOREIGN KEY (member_id) REFERENCES members(id) ON DELETE CASCADE
            );

            -- 철저한 익명 저장: 어떤 API도 rater_id + grade 조합을 외부로 노출하지 않음 (임원 포함)
            CREATE TABLE IF NOT EXISTS ratings (
                rater_id INTEGER NOT NULL,
                target_id INTEGER NOT NULL,
                grade TEXT NOT NULL,             -- 'S','A','B','C','D','MERC'
                updated_at TEXT DEFAULT '',
                PRIMARY KEY (rater_id, target_id),
                FOREIGN KEY (rater_id) REFERENCES members(id) ON DELETE CASCADE,
                FOREIGN KEY (target_id) REFERENCES members(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS matches (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                season TEXT NOT NULL DEFAULT '2026',
                matchday INTEGER NOT NULL DEFAULT 1,
                title TEXT NOT NULL,
                status_label TEXT NOT NULL DEFAULT '끝난 경기',
                match_date TEXT NOT NULL,
                match_time TEXT NOT NULL,
                location TEXT NOT NULL,
                mom_name TEXT DEFAULT '',
                team_a_name TEXT DEFAULT '주황',
                team_b_name TEXT DEFAULT '노랑',
                team_a_json TEXT NOT NULL,
                team_b_json TEXT NOT NULL,
                scores_json TEXT NOT NULL DEFAULT '[]',
                status TEXT DEFAULT 'finished',  -- 'finished' | 'scheduled'
                created_at TEXT DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS polls (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                match_date TEXT NOT NULL,
                match_time TEXT NOT NULL,
                location TEXT NOT NULL,
                deadline TEXT DEFAULT '',
                is_open INTEGER DEFAULT 1,
                created_by INTEGER,
                created_at TEXT DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS poll_votes (
                poll_id INTEGER NOT NULL,
                member_id INTEGER NOT NULL,
                choice TEXT NOT NULL,            -- 'yes' | 'no' | 'maybe'
                updated_at TEXT DEFAULT '',
                PRIMARY KEY (poll_id, member_id),
                FOREIGN KEY (poll_id) REFERENCES polls(id) ON DELETE CASCADE,
                FOREIGN KEY (member_id) REFERENCES members(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS ledger (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tx_type TEXT NOT NULL,           -- 'in' (입금) | 'out' (지출)
                title TEXT NOT NULL,
                amount INTEGER NOT NULL,
                tx_date TEXT NOT NULL,
                memo TEXT DEFAULT '',
                created_by INTEGER,
                created_at TEXT DEFAULT ''
            );
            """
        )

        # 최초 1회 시드 (실제 풋살살 동호회 흐름을 바로 보고 테스트할 수 있도록 구성)
        if conn.execute("SELECT COUNT(*) FROM members").fetchone()[0] == 0:
            now = datetime.now().strftime("%Y-%m-%d %H:%M")
            seed_members = [
                ("deoggyu", "1234", "덕규", 10, "FW", "admin", "approved", 86, 68, 84, 82, 85, 88, 6, 8, 8, 2),
                ("minsu", "1234", "김민수", 7, "MF", "member", "approved", 82, 74, 89, 86, 80, 78, 5, 11, 8, 3),
                ("jihoon", "1234", "박지훈", 9, "FW", "member", "approved", 90, 62, 76, 80, 88, 91, 9, 5, 7, 1),
                ("seojun", "1234", "이서준", 4, "DF", "member", "approved", 64, 89, 78, 84, 79, 60, 2, 4, 8, 1),
                ("doyoon", "1234", "최도윤", 8, "MF", "member", "approved", 76, 72, 82, 80, 75, 72, 3, 6, 6, 0),
                ("haneul", "1234", "정하늘", 1, "GK", "member", "approved", 45, 88, 72, 70, 65, 42, 0, 1, 7, 1),
                ("taeyang", "1234", "강태양", 11, "FW", "member", "approved", 74, 60, 68, 76, 82, 71, 4, 3, 6, 0),
                ("woojin", "1234", "윤우진", 5, "DF", "member", "approved", 58, 82, 70, 78, 72, 54, 1, 2, 6, 0),
                ("junho", "1234", "송준호", 14, "MF", "member", "approved", 64, 66, 68, 72, 70, 62, 1, 2, 4, 0),
                ("siwoo", "1234", "한시우", 22, "GK", "member", "approved", 52, 74, 64, 72, 66, 50, 0, 1, 4, 0),
                ("newbie", "1234", "김신입", 99, "MF", "member", "pending", 60, 60, 60, 65, 64, 58, 0, 0, 0, 0),
            ]
            ids: dict[str, int] = {}
            for u, pw, nm, num, pos, role, st, sa, sd, sp, sst, ssp, sf, g, a, ap, mom in seed_members:
                cur = conn.execute(
                    """
                    INSERT INTO members
                      (username, password_hash, name, number, position, role, status,
                       stat_atk, stat_def, stat_pas, stat_sta, stat_spd, stat_fin,
                       goals, assists, apps, mom_count, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (u, _make_pw(pw), nm, num, pos, role, st, sa, sd, sp, sst, ssp, sf, g, a, ap, mom, now),
                )
                ids[u] = int(cur.lastrowid)

            # 익명 샘플 평가 (3명 이상 평가된 회원은 티어 공개, 미만은 평가중 N/3)
            sample_grades = [
                ("minsu", "deoggyu", "S"), ("jihoon", "deoggyu", "A"), ("seojun", "deoggyu", "S"), ("doyoon", "deoggyu", "A"),
                ("deoggyu", "minsu", "S"), ("jihoon", "minsu", "S"), ("seojun", "minsu", "A"), ("haneul", "minsu", "S"),
                ("minsu", "jihoon", "S"), ("seojun", "jihoon", "A"), ("doyoon", "jihoon", "S"),
                ("minsu", "seojun", "A"), ("jihoon", "seojun", "A"), ("haneul", "seojun", "A"),
                ("minsu", "doyoon", "B"), ("jihoon", "doyoon", "B"), ("seojun", "doyoon", "A"),
                ("minsu", "haneul", "A"), ("seojun", "haneul", "A"), ("doyoon", "haneul", "B"),
                ("minsu", "taeyang", "B"), ("jihoon", "taeyang", "B"), ("seojun", "taeyang", "C"),
                ("minsu", "woojin", "C"), ("seojun", "woojin", "B"), ("doyoon", "woojin", "C"),
                ("minsu", "junho", "C"), ("seojun", "junho", "D"),
                ("minsu", "siwoo", "D"),
            ]
            for r_u, t_u, gr in sample_grades:
                conn.execute(
                    "INSERT OR REPLACE INTO ratings (rater_id, target_id, grade, updated_at) VALUES (?, ?, ?, ?)",
                    (ids[r_u], ids[t_u], gr, now),
                )

            team_a1 = [
                {"id": ids["haneul"], "name": "정하늘", "num": 1, "pos": "GK", "x": 50, "y": 80},
                {"id": ids["seojun"], "name": "이서준", "num": 4, "pos": "DF", "x": 20, "y": 54},
                {"id": ids["deoggyu"], "name": "덕규", "num": 10, "pos": "FW", "x": 50, "y": 28},
                {"id": ids["woojin"], "name": "윤우진", "num": 5, "pos": "DF", "x": 80, "y": 54},
            ]
            team_b1 = [
                {"id": ids["siwoo"], "name": "한시우", "num": 22, "pos": "GK", "x": 50, "y": 80},
                {"id": ids["jihoon"], "name": "박지훈", "num": 9, "pos": "FW", "x": 24, "y": 38},
                {"id": ids["minsu"], "name": "김민수", "num": 7, "pos": "MF", "x": 50, "y": 50},
                {"id": ids["doyoon"], "name": "최도윤", "num": 8, "pos": "DF", "x": 76, "y": 40},
            ]
            scores1 = [
                {
                    "game": "1경기",
                    "scoreA": 2,
                    "scoreB": 1,
                    "events": [
                        {"team": "A", "scorer": "덕규", "assist": "이서준"},
                        {"team": "B", "scorer": "박지훈", "assist": "김민수"},
                        {"team": "A", "scorer": "이서준", "assist": "덕규"},
                    ],
                },
                {
                    "game": "2경기",
                    "scoreA": 1,
                    "scoreB": 1,
                    "events": [
                        {"team": "B", "scorer": "최도윤", "assist": "김민수"},
                        {"team": "A", "scorer": "덕규", "assist": ""},
                    ],
                },
            ]
            conn.execute(
                """
                INSERT INTO matches (season, matchday, title, status_label, match_date, match_time, location, mom_name, team_a_name, team_b_name, team_a_json, team_b_json, scores_json, status, created_at)
                VALUES ('2026', 1, '매치데이 1', '끝난 경기', '12월 22일 화요일', '20:00', '시립 풋살파크 A구장', '김민수', '주황', '노랑', ?, ?, ?, 'finished', ?)
                """,
                (json.dumps(team_a1, ensure_ascii=False), json.dumps(team_b1, ensure_ascii=False), json.dumps(scores1, ensure_ascii=False), now),
            )

            team_a2 = [
                {"id": ids["haneul"], "name": "정하늘", "num": 1, "pos": "GK", "x": 50, "y": 80},
                {"id": ids["seojun"], "name": "이서준", "num": 4, "pos": "DF", "x": 20, "y": 54},
                {"id": ids["deoggyu"], "name": "덕규", "num": 10, "pos": "FW", "x": 50, "y": 28},
                {"id": ids["woojin"], "name": "윤우진", "num": 5, "pos": "DF", "x": 80, "y": 54},
            ]
            team_b2 = [
                {"id": ids["siwoo"], "name": "한시우", "num": 22, "pos": "GK", "x": 50, "y": 80},
                {"id": ids["jihoon"], "name": "박지훈", "num": 9, "pos": "FW", "x": 24, "y": 38},
                {"id": ids["taeyang"], "name": "강태양", "num": 11, "pos": "FW", "x": 76, "y": 40},
                {"id": ids["minsu"], "name": "김민수", "num": 7, "pos": "MF", "x": 50, "y": 54},
            ]
            scores2 = [
                {
                    "game": "1경기",
                    "scoreA": 2,
                    "scoreB": 2,
                    "events": [
                        {"team": "B", "scorer": "박지훈", "assist": "김민수"},
                        {"team": "A", "scorer": "덕규", "assist": "이서준"},
                        {"team": "A", "scorer": "덕규", "assist": ""},
                        {"team": "B", "scorer": "강태양", "assist": "김민수"},
                    ],
                }
            ]
            conn.execute(
                """
                INSERT INTO matches (season, matchday, title, status_label, match_date, match_time, location, mom_name, team_a_name, team_b_name, team_a_json, team_b_json, scores_json, status, created_at)
                VALUES ('2026', 2, '매치데이 2', '끝난 경기', '12월 29일 화요일', '19:50', '시립 풋살파크 A구장', '덕규', '주황', '노랑', ?, ?, ?, 'finished', ?)
                """,
                (json.dumps(team_a2, ensure_ascii=False), json.dumps(team_b2, ensure_ascii=False), json.dumps(scores2, ensure_ascii=False), now),
            )

            # 최초 진행 중인 경기 투표 1건 시드
            pcur = conn.execute(
                """
                INSERT INTO polls (title, match_date, match_time, location, deadline, is_open, created_by, created_at)
                VALUES (?, ?, ?, ?, ?, 1, ?, ?)
                """,
                ("신년 첫 정기 경기 참석 투표", "1월 5일 화요일", "20:00 ~ 22:00", "시립 풋살파크 A구장", "1월 4일 18:00 마감", ids["deoggyu"], now),
            )
            pid = int(pcur.lastrowid)
            for u, ch in [("deoggyu", "yes"), ("minsu", "yes"), ("jihoon", "yes"), ("seojun", "yes"), ("doyoon", "maybe"), ("taeyang", "no"), ("haneul", "yes")]:
                conn.execute(
                    "INSERT INTO poll_votes (poll_id, member_id, choice, updated_at) VALUES (?, ?, ?, ?)",
                    (pid, ids[u], ch, now),
                )

            # 공용 회비통장 샘플 장부 시드
            seed_ledger = [
                ("in", "12월 정기 회비 (10명)", 300000, "2026-12-01", "월 3만 원 × 10명", ids["deoggyu"]),
                ("out", "매치데이 1 구장비", 110000, "2026-12-22", "시립 풋살파크 A구장 2시간", ids["deoggyu"]),
                ("out", "매치데이 2 구장비", 110000, "2026-12-29", "시립 풋살파크 A구장 2시간", ids["deoggyu"]),
                ("out", "생수 · 이온음료", 24000, "2026-12-29", "총무 공용카드 결제", ids["deoggyu"]),
            ]
            for tt, ti, am, td, mm, cb in seed_ledger:
                conn.execute(
                    "INSERT INTO ledger (tx_type, title, amount, tx_date, memo, created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (tt, ti, am, td, mm, cb, now),
                )

        # 기존 DB 마이그레이션 시 장부가 비어 있으면 초기 예시 1회 채움
        if conn.execute("SELECT COUNT(*) FROM ledger").fetchone()[0] == 0:
            now = datetime.now().strftime("%Y-%m-%d %H:%M")
            adm_row = conn.execute("SELECT id FROM members WHERE role = 'admin' LIMIT 1").fetchone()
            adm_id = adm_row[0] if adm_row else None
            for tt, ti, am, td, mm in [
                ("in", "12월 정기 회비 (10명)", 300000, "2026-12-01", "월 3만 원 × 10명"),
                ("out", "매치데이 1 구장비", 110000, "2026-12-22", "시립 풋살파크 A구장 2시간"),
                ("out", "매치데이 2 구장비", 110000, "2026-12-29", "시립 풋살파크 A구장 2시간"),
                ("out", "생수 · 이온음료", 24000, "2026-12-29", "총무 공용카드 결제"),
            ]:
                conn.execute(
                    "INSERT INTO ledger (tx_type, title, amount, tx_date, memo, created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (tt, ti, am, td, mm, adm_id, now),
                )


def _current_member(conn: sqlite3.Connection) -> sqlite3.Row | None:
    auth = request.headers.get("Authorization", "")
    token = auth[7:].strip() if auth.startswith("Bearer ") else ""
    if not token:
        return None
    return conn.execute(
        "SELECT m.* FROM sessions s JOIN members m ON m.id = s.member_id WHERE s.token = ?",
        (token,),
    ).fetchone()


def _tier_map(conn: sqlite3.Connection) -> dict[int, dict[str, Any]]:
    rows = conn.execute("SELECT target_id, grade FROM ratings WHERE grade IN ('S','A','B','C','D')").fetchall()
    buckets: dict[int, list[int]] = {}
    for r in rows:
        buckets.setdefault(r["target_id"], []).append(GRADE_SCORE[r["grade"]])
    out: dict[int, dict[str, Any]] = {}
    for tid, scores in buckets.items():
        cnt = len(scores)
        avg = round(sum(scores) / cnt, 2) if cnt else None
        out[tid] = {"count": cnt, "avgScore": avg if cnt >= 3 else None, "tier": _score_to_tier(avg, cnt)}
    return out


def _serialize_member(row: sqlite3.Row, tinfo: dict[str, Any], my_grade: str | None = None, include_private: bool = True) -> dict[str, Any]:
    return {
        "id": row["id"],
        "username": row["username"],
        "name": row["name"],
        "number": row["number"],
        "position": row["position"],
        "role": row["role"],
        "status": row["status"],
        "photo": (row["photo"] or "") if include_private else "",
        "stats": {
            "atk": row["stat_atk"],
            "def": row["stat_def"],
            "pas": row["stat_pas"],
            "sta": row["stat_sta"],
            "spd": row["stat_spd"],
            "fin": row["stat_fin"],
        },
        "goals": row["goals"],
        "assists": row["assists"],
        "apps": row["apps"],
        "mom": row["mom_count"],
        "tier": tinfo.get("tier", "PENDING") if include_private else "LOCKED",
        "avgScore": tinfo.get("avgScore") if include_private else None,
        "ratingCount": tinfo.get("count", 0) if include_private else 0,
        "myGrade": my_grade if include_private else None,
    }


def _enrich_match(row: sqlite3.Row, by_id: dict[int, dict[str, Any]], include_private: bool) -> dict[str, Any]:
    ta = json.loads(row["team_a_json"])
    tb = json.loads(row["team_b_json"])
    for team in (ta, tb):
        for p in team:
            info = by_id.get(p.get("id"))
            if info:
                p["name"] = info["name"]
                p["num"] = info["number"]
                p["tier"] = info["tier"] if include_private else None
                p["photo"] = info["photo"] if include_private else ""
    return {
        "id": row["id"],
        "season": row["season"],
        "matchday": row["matchday"],
        "title": row["title"],
        "statusLabel": row["status_label"],
        "date": row["match_date"],
        "time": row["match_time"],
        "location": row["location"],
        "mom": row["mom_name"],
        "teamAName": row["team_a_name"],
        "teamBName": row["team_b_name"],
        "teamA": ta,
        "teamB": tb,
        "playerCount": len(ta) + len(tb),
        "scores": json.loads(row["scores_json"]),
        "status": row["status"],
    }


def _snapshot(conn: sqlite3.Connection, me: sqlite3.Row | None) -> dict[str, Any]:
    tmap = _tier_map(conn)
    logged_in = me is not None and me["status"] == "approved"
    my_ratings: dict[int, str] = {}
    if logged_in:
        for r in conn.execute("SELECT target_id, grade FROM ratings WHERE rater_id = ?", (me["id"],)).fetchall():
            my_ratings[r["target_id"]] = r["grade"]

    rows = conn.execute("SELECT * FROM members WHERE status = 'approved' ORDER BY name ASC").fetchall()
    members = [_serialize_member(r, tmap.get(r["id"], {}), my_ratings.get(r["id"]), logged_in) for r in rows]
    by_id = {m["id"]: m for m in members}

    pending_members = []
    if logged_in and me["role"] == "admin":
        for r in conn.execute("SELECT * FROM members WHERE status = 'pending' ORDER BY id DESC").fetchall():
            pending_members.append(_serialize_member(r, {}, None, True))

    m_rows = conn.execute("SELECT * FROM matches ORDER BY matchday DESC, id DESC").fetchall()
    matches = [_enrich_match(r, by_id, logged_in) for r in m_rows]

    # 경기 투표 목록 (최신순)
    p_rows = conn.execute("SELECT * FROM polls ORDER BY is_open DESC, id DESC LIMIT 5").fetchall()
    polls = []
    for pr in p_rows:
        v_rows = conn.execute(
            """
            SELECT pv.member_id, pv.choice, m.name, m.position, m.number
            FROM poll_votes pv
            JOIN members m ON m.id = pv.member_id
            WHERE pv.poll_id = ?
            ORDER BY m.name ASC
            """,
            (pr["id"],),
        ).fetchall()
        yes_list = [v["name"] for v in v_rows if v["choice"] == "yes"]
        maybe_list = [v["name"] for v in v_rows if v["choice"] == "maybe"]
        no_list = [v["name"] for v in v_rows if v["choice"] == "no"]
        my_choice = None
        if logged_in:
            for v in v_rows:
                if v["member_id"] == me["id"]:
                    my_choice = v["choice"]
                    break
        polls.append({
            "id": pr["id"],
            "title": pr["title"],
            "date": pr["match_date"],
            "time": pr["match_time"],
            "location": pr["location"],
            "deadline": pr["deadline"],
            "isOpen": bool(pr["is_open"]),
            "yes": yes_list,
            "maybe": maybe_list,
            "no": no_list,
            "yesCount": len(yes_list),
            "maybeCount": len(maybe_list),
            "noCount": len(no_list),
            "myChoice": my_choice,
        })

    # 공용 회비통장 장부 (모두 투명하게 열람, 등록/삭제는 임원)
    l_rows = conn.execute("SELECT * FROM ledger ORDER BY tx_date DESC, id DESC LIMIT 100").fetchall()
    total_in = sum(r["amount"] for r in l_rows if r["tx_type"] == "in")
    total_out = sum(r["amount"] for r in l_rows if r["tx_type"] == "out")
    ledger_items = [
        {
            "id": r["id"],
            "type": r["tx_type"],
            "title": r["title"],
            "amount": r["amount"],
            "date": r["tx_date"],
            "memo": r["memo"] or "",
        }
        for r in l_rows
    ]

    return {
        "clubName": "풋살살",
        "season": "2026",
        "loggedIn": logged_in,
        "me": _serialize_member(me, tmap.get(me["id"], {}), None, True) if logged_in else None,
        "members": members,
        "pendingCount": conn.execute("SELECT COUNT(*) FROM members WHERE status = 'pending'").fetchone()[0],
        "pendingMembers": pending_members,
        "currentMatch": matches[0] if matches else None,
        "pastMatches": matches,
        "polls": polls,
        "ledger": {
            "balance": total_in - total_out,
            "totalIn": total_in,
            "totalOut": total_out,
            "items": ledger_items,
        },
    }


@app.get("/")
def web_home():
    _init_db()
    with _db() as conn:
        snap = _snapshot(conn, None)
    return render_template("index.html", initial_data=snap)


@app.get("/api/load")
def api_load():
    _init_db()
    with _db() as conn:
        return jsonify(_snapshot(conn, None))


@app.get("/api/state")
def api_state():
    _init_db()
    with _db() as conn:
        me = _current_member(conn)
        return jsonify(_snapshot(conn, me))


@app.post("/api/auth/login")
def api_login():
    _init_db()
    body = request.get_json(silent=True) or {}
    username = str(body.get("username", "")).strip()
    password = str(body.get("password", ""))
    if not username or not password:
        return jsonify(error="아이디와 비밀번호를 입력해 주세요."), 400
    with _db() as conn:
        row = conn.execute("SELECT * FROM members WHERE username = ?", (username,)).fetchone()
        if not row or not _verify_pw(password, row["password_hash"]):
            return jsonify(error="아이디 또는 비밀번호가 맞지 않아요."), 401
        if row["status"] == "pending":
            return jsonify(error="임원 승인 대기 중이에요. 승인 후 로그인할 수 있어요."), 403
        if row["status"] == "rejected":
            return jsonify(error="가입이 반려된 계정이에요."), 403
        token = secrets.token_urlsafe(24)
        conn.execute(
            "INSERT INTO sessions (token, member_id, created_at) VALUES (?, ?, ?)",
            (token, row["id"], datetime.now().strftime("%Y-%m-%d %H:%M")),
        )
        snap = _snapshot(conn, row)
        snap["token"] = token
        return jsonify(snap)


@app.post("/api/auth/register")
def api_register():
    _init_db()
    body = request.get_json(silent=True) or {}
    username = str(body.get("username", "")).strip().lower()
    password = str(body.get("password", ""))
    name = str(body.get("name", "")).strip()
    position = str(body.get("position", "MF")).upper()
    if position not in ("FW", "MF", "DF", "GK"):
        position = "MF"
    try:
        number = max(1, min(99, int(body.get("number", 10))))
    except (TypeError, ValueError):
        number = 10
    if not username or not password or not name:
        return jsonify(error="이름, 아이디, 비밀번호를 모두 입력해 주세요."), 400
    if len(password) < 4:
        return jsonify(error="비밀번호는 4자 이상으로 설정해 주세요."), 400
    with _db() as conn:
        if conn.execute("SELECT 1 FROM members WHERE username = ?", (username,)).fetchone():
            return jsonify(error="이미 사용 중인 아이디예요."), 409
        conn.execute(
            "INSERT INTO members (username, password_hash, name, number, position, role, status, created_at) VALUES (?, ?, ?, ?, ?, 'member', 'pending', ?)",
            (username, _make_pw(password), name, number, position, datetime.now().strftime("%Y-%m-%d %H:%M")),
        )
    return jsonify(ok=True, message="회원가입 신청 완료! 임원 승인 후 로그인할 수 있어요.")


@app.post("/api/auth/logout")
def api_logout():
    _init_db()
    auth = request.headers.get("Authorization", "")
    token = auth[7:].strip() if auth.startswith("Bearer ") else ""
    if token:
        with _db() as conn:
            conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
    return jsonify(ok=True)


@app.post("/api/ratings")
def api_rate():
    _init_db()
    body = request.get_json(silent=True) or {}
    grade = str(body.get("grade", "")).upper()
    try:
        target_id = int(body.get("targetId", 0))
    except (TypeError, ValueError):
        return jsonify(error="잘못된 회원이에요."), 400
    if grade not in ("S", "A", "B", "C", "D", "MERC"):
        return jsonify(error="S~D 또는 용병을 선택해 주세요."), 400
    with _db() as conn:
        me = _current_member(conn)
        if not me or me["status"] != "approved":
            return jsonify(error="로그인 후 평가할 수 있어요."), 401
        if target_id == me["id"]:
            return jsonify(error="본인은 평가할 수 없어요."), 400
        if not conn.execute("SELECT 1 FROM members WHERE id = ? AND status = 'approved'", (target_id,)).fetchone():
            return jsonify(error="대상 회원을 찾을 수 없어요."), 404
        conn.execute(
            """
            INSERT INTO ratings (rater_id, target_id, grade, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(rater_id, target_id) DO UPDATE SET grade = excluded.grade, updated_at = excluded.updated_at
            """,
            (me["id"], target_id, grade, datetime.now().strftime("%Y-%m-%d %H:%M")),
        )
        return jsonify(_snapshot(conn, me))


@app.post("/api/me/profile")
def api_update_profile():
    _init_db()
    body = request.get_json(silent=True) or {}
    with _db() as conn:
        me = _current_member(conn)
        if not me:
            return jsonify(error="로그인이 필요해요."), 401
        name = str(body.get("name", me["name"])).strip() or me["name"]
        position = str(body.get("position", me["position"])).upper()
        if position not in ("FW", "MF", "DF", "GK"):
            position = me["position"]
        try:
            number = max(1, min(99, int(body.get("number", me["number"]))))
        except (TypeError, ValueError):
            number = me["number"]
        photo = me["photo"] or ""
        if "photo" in body:
            cand = str(body.get("photo") or "")
            if cand == "" or (cand.startswith("data:image/") and len(cand) <= 130000):
                photo = cand
            else:
                return jsonify(error="사진이 너무 커요. 다시 선택해 주세요."), 400
        conn.execute(
            "UPDATE members SET name = ?, position = ?, number = ?, photo = ? WHERE id = ?",
            (name, position, number, photo, me["id"]),
        )
        me2 = conn.execute("SELECT * FROM members WHERE id = ?", (me["id"],)).fetchone()
        return jsonify(_snapshot(conn, me2))


@app.post("/api/admin/approve")
def api_admin_approve():
    _init_db()
    body = request.get_json(silent=True) or {}
    try:
        mid = int(body.get("memberId", 0))
    except (TypeError, ValueError):
        return jsonify(error="잘못된 회원 ID예요."), 400
    action = str(body.get("action", "approve"))
    new_status = "approved" if action == "approve" else "rejected"
    with _db() as conn:
        me = _current_member(conn)
        if not me or me["role"] != "admin":
            return jsonify(error="임원 권한이 필요해요."), 403
        conn.execute("UPDATE members SET status = ? WHERE id = ?", (new_status, mid))
        return jsonify(_snapshot(conn, me))


@app.post("/api/admin/role")
def api_admin_role():
    _init_db()
    body = request.get_json(silent=True) or {}
    try:
        mid = int(body.get("memberId", 0))
    except (TypeError, ValueError):
        return jsonify(error="잘못된 회원 ID예요."), 400
    role = str(body.get("role", "member"))
    if role not in ("admin", "member"):
        return jsonify(error="권한 값이 올바르지 않아요."), 400
    with _db() as conn:
        me = _current_member(conn)
        if not me or me["role"] != "admin":
            return jsonify(error="임원 권한이 필요해요."), 403
        conn.execute("UPDATE members SET role = ? WHERE id = ?", (role, mid))
        return jsonify(_snapshot(conn, me))


@app.post("/api/admin/stats")
def api_admin_stats():
    _init_db()
    body = request.get_json(silent=True) or {}
    try:
        mid = int(body.get("memberId", 0))
        d_goals = int(body.get("goals", 0))
        d_assists = int(body.get("assists", 0))
        d_apps = int(body.get("apps", 0))
        d_mom = int(body.get("mom", 0))
    except (TypeError, ValueError):
        return jsonify(error="숫자를 확인해 주세요."), 400
    with _db() as conn:
        me = _current_member(conn)
        if not me or me["role"] != "admin":
            return jsonify(error="임원 권한이 필요해요."), 403
        conn.execute(
            """
            UPDATE members
            SET goals = MAX(0, goals + ?),
                assists = MAX(0, assists + ?),
                apps = MAX(0, apps + ?),
                mom_count = MAX(0, mom_count + ?)
            WHERE id = ?
            """,
            (d_goals, d_assists, d_apps, d_mom, mid),
        )
        return jsonify(_snapshot(conn, me))


@app.post("/api/admin/shuffle-teams")
def api_shuffle_teams():
    import random

    _init_db()
    with _db() as conn:
        me = _current_member(conn)
        if not me or me["role"] != "admin":
            return jsonify(error="임원 권한이 필요해요."), 403
        m_row = conn.execute("SELECT * FROM matches ORDER BY matchday DESC, id DESC LIMIT 1").fetchone()
        if not m_row:
            return jsonify(error="경기가 없어요."), 404
        rows = conn.execute("SELECT * FROM members WHERE status = 'approved'").fetchall()
        tmap = _tier_map(conn)
        pool = [{"row": r, "score": tmap.get(r["id"], {}).get("avgScore") or 2.8} for r in rows]
        random.shuffle(pool)
        pool.sort(key=lambda x: x["score"], reverse=True)
        pick = pool[:8]
        ta, tb = [], []
        for idx, item in enumerate(pick):
            (ta if idx % 4 in (0, 3) else tb).append(item["row"])
        slots = [(50, 80), (20, 54), (50, 28), (80, 54)]
        def place(lst):
            return [{"id": r["id"], "name": r["name"], "num": r["number"], "pos": r["position"], "x": slots[i % 4][0], "y": slots[i % 4][1]} for i, r in enumerate(lst)]
        conn.execute(
            "UPDATE matches SET team_a_json = ?, team_b_json = ? WHERE id = ?",
            (json.dumps(place(ta), ensure_ascii=False), json.dumps(place(tb), ensure_ascii=False), m_row["id"]),
        )
        return jsonify(_snapshot(conn, me))


def _format_time_text(raw: str) -> str:
    s = str(raw or "").strip()
    if not s:
        return "20:00 ~ 22:00"
    digits = re.sub(r"\D", "", s)
    # Only auto-rewrite if user entered pure digits or simple separator without colons
    if ":" not in s and digits:
        def _hhmm(h_str: str, m_str: str = "00") -> str:
            h = max(0, min(23, int(h_str)))
            m = max(0, min(59, int(m_str)))
            return f"{h:02d}:{m:02d}"
        if len(digits) == 8:
            return f"{_hhmm(digits[0:2], digits[2:4])} ~ {_hhmm(digits[4:6], digits[6:8])}"
        if len(digits) == 4:
            a, b = int(digits[0:2]), int(digits[2:4])
            if b <= 23 and (b - a >= 1 or a >= 18):
                # e.g. 2022 -> 20:00 ~ 22:00
                return f"{_hhmm(digits[0:2], '00')} ~ {_hhmm(digits[2:4], '00')}"
            return _hhmm(digits[0:2], digits[2:4])
        if len(digits) == 3:
            # e.g. 911 -> 09:00 ~ 11:00
            return f"{_hhmm(digits[0:1], '00')} ~ {_hhmm(digits[1:3], '00')}"
        if len(digits) == 2:
            return _hhmm(digits, "00")
        if len(digits) == 1:
            return _hhmm(digits, "00")
    return s


@app.post("/api/polls")
def api_create_poll():
    _init_db()
    body = request.get_json(silent=True) or {}
    title = str(body.get("title", "")).strip() or "정기 경기 참석 투표"
    m_date = str(body.get("date", "")).strip() or "날짜 미정"
    m_time = _format_time_text(body.get("time", ""))
    loc = str(body.get("location", "")).strip() or "미정"
    deadline = str(body.get("deadline", "")).strip()
    with _db() as conn:
        me = _current_member(conn)
        if not me or me["role"] != "admin":
            return jsonify(error="임원 권한이 필요해요."), 403
        conn.execute(
            """
            INSERT INTO polls (title, match_date, match_time, location, deadline, is_open, created_by, created_at)
            VALUES (?, ?, ?, ?, ?, 1, ?, ?)
            """,
            (title, m_date, m_time, loc, deadline, me["id"], datetime.now().strftime("%Y-%m-%d %H:%M")),
        )
        return jsonify(_snapshot(conn, me))


@app.post("/api/polls/<int:poll_id>/vote")
def api_vote_poll(poll_id: int):
    _init_db()
    body = request.get_json(silent=True) or {}
    choice = str(body.get("choice", "")).lower()
    if choice not in ("yes", "no", "maybe"):
        return jsonify(error="참석/미정/불참 중 선택해 주세요."), 400
    with _db() as conn:
        me = _current_member(conn)
        if not me or me["status"] != "approved":
            return jsonify(error="로그인 후 투표할 수 있어요."), 401
        pr = conn.execute("SELECT is_open FROM polls WHERE id = ?", (poll_id,)).fetchone()
        if not pr:
            return jsonify(error="투표를 찾을 수 없어요."), 404
        if not pr["is_open"]:
            return jsonify(error="이미 마감된 투표예요."), 400
        conn.execute(
            """
            INSERT INTO poll_votes (poll_id, member_id, choice, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(poll_id, member_id) DO UPDATE SET choice = excluded.choice, updated_at = excluded.updated_at
            """,
            (poll_id, me["id"], choice, datetime.now().strftime("%Y-%m-%d %H:%M")),
        )
        return jsonify(_snapshot(conn, me))


@app.post("/api/polls/<int:poll_id>/toggle")
def api_toggle_poll(poll_id: int):
    _init_db()
    with _db() as conn:
        me = _current_member(conn)
        if not me or me["role"] != "admin":
            return jsonify(error="임원 권한이 필요해요."), 403
        pr = conn.execute("SELECT is_open FROM polls WHERE id = ?", (poll_id,)).fetchone()
        if not pr:
            return jsonify(error="투표를 찾을 수 없어요."), 404
        new_open = 0 if pr["is_open"] else 1
        conn.execute("UPDATE polls SET is_open = ? WHERE id = ?", (new_open, poll_id))
        return jsonify(_snapshot(conn, me))


@app.put("/api/polls/<int:poll_id>")
def api_update_poll(poll_id: int):
    _init_db()
    body = request.get_json(silent=True) or {}
    title = str(body.get("title", "")).strip() or "정기 경기 참석 투표"
    m_date = str(body.get("date", "")).strip() or "날짜 미정"
    m_time = _format_time_text(body.get("time", ""))
    loc = str(body.get("location", "")).strip() or "미정"
    deadline = str(body.get("deadline", "")).strip()
    with _db() as conn:
        me = _current_member(conn)
        if not me or me["role"] != "admin":
            return jsonify(error="임원 권한이 필요해요."), 403
        pr = conn.execute("SELECT id FROM polls WHERE id = ?", (poll_id,)).fetchone()
        if not pr:
            return jsonify(error="투표를 찾을 수 없어요."), 404
        conn.execute(
            "UPDATE polls SET title = ?, match_date = ?, match_time = ?, location = ?, deadline = ? WHERE id = ?",
            (title, m_date, m_time, loc, deadline, poll_id),
        )
        return jsonify(_snapshot(conn, me))


@app.post("/api/polls/<int:poll_id>/auto-team")
def api_poll_auto_team(poll_id: int):
    """투표에서 '참석' 누른 회원만 모아 티어 평균 기준 밸런스 자동 팀 편성."""
    import random

    _init_db()
    with _db() as conn:
        me = _current_member(conn)
        if not me or me["role"] != "admin":
            return jsonify(error="임원 권한이 필요해요."), 403
        rows = conn.execute(
            """
            SELECT m.* FROM poll_votes pv
            JOIN members m ON m.id = pv.member_id
            WHERE pv.poll_id = ? AND pv.choice = 'yes' AND m.status = 'approved'
            """,
            (poll_id,),
        ).fetchall()
        if len(rows) < 2:
            return jsonify(error="참석 투표한 회원이 2명 이상 있어야 팀을 짤 수 있어요."), 400
        m_row = conn.execute("SELECT * FROM matches ORDER BY matchday DESC, id DESC LIMIT 1").fetchone()
        if not m_row:
            return jsonify(error="라인업을 반영할 경기가 없어요."), 404

        tmap = _tier_map(conn)
        pool = [{"row": r, "score": tmap.get(r["id"], {}).get("avgScore") or 2.8} for r in rows]
        random.shuffle(pool)
        pool.sort(key=lambda x: x["score"], reverse=True)
        ta, tb = [], []
        for idx, item in enumerate(pool):
            (ta if idx % 4 in (0, 3) else tb).append(item["row"])

        slots = [(50, 82), (22, 56), (78, 56), (50, 28), (28, 30), (72, 30)]
        def place(lst):
            return [
                {"id": r["id"], "name": r["name"], "num": r["number"], "pos": r["position"], "x": slots[i % len(slots)][0], "y": slots[i % len(slots)][1]}
                for i, r in enumerate(lst)
            ]

        conn.execute(
            "UPDATE matches SET team_a_json = ?, team_b_json = ? WHERE id = ?",
            (json.dumps(place(ta), ensure_ascii=False), json.dumps(place(tb), ensure_ascii=False), m_row["id"]),
        )
        return jsonify(_snapshot(conn, me))


@app.post("/api/ledger")
def api_add_ledger():
    _init_db()
    body = request.get_json(silent=True) or {}
    tx_type = str(body.get("type", "out"))
    if tx_type not in ("in", "out"):
        return jsonify(error="입금/지출 구분을 확인해 주세요."), 400
    title = str(body.get("title", "")).strip()
    memo = str(body.get("memo", "")).strip()
    tx_date = str(body.get("date", "")).strip() or datetime.now().strftime("%Y-%m-%d")
    try:
        amount = int(str(body.get("amount", 0)).replace(",", "").strip())
    except ValueError:
        return jsonify(error="금액은 숫자로 입력해 주세요."), 400
    if not title or amount <= 0:
        return jsonify(error="항목명과 0원 초과 금액을 입력해 주세요."), 400

    with _db() as conn:
        me = _current_member(conn)
        if not me or me["role"] != "admin":
            return jsonify(error="총무/임원 권한이 필요해요."), 403
        conn.execute(
            "INSERT INTO ledger (tx_type, title, amount, tx_date, memo, created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (tx_type, title, amount, tx_date, memo, me["id"], datetime.now().strftime("%Y-%m-%d %H:%M")),
        )
        return jsonify(_snapshot(conn, me))


@app.delete("/api/ledger/<int:tx_id>")
def api_del_ledger(tx_id: int):
    _init_db()
    with _db() as conn:
        me = _current_member(conn)
        if not me or me["role"] != "admin":
            return jsonify(error="총무/임원 권한이 필요해요."), 403
        conn.execute("DELETE FROM ledger WHERE id = ?", (tx_id,))
        return jsonify(_snapshot(conn, me))




if __name__ == "__main__":
    _init_db()
    port = int(os.environ.get("PORT", "5000"))
    app.run(host="0.0.0.0", port=port, debug=False)
