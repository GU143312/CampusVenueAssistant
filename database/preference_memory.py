"""Explicit, local soft preferences. The storage schema is also the allowlist."""

BUILDINGS = ("B", "C", "O", "N")
SAVE_HELP = "输入「/同意记住 楼栋 N」（B/C/O/N）或「/同意记住 插座 优先」，授权在本路线的新对话中用于排序。"
HELP = SAVE_HELP + "输入「/查看偏好」查看，或「/清除偏好」全部删除。"


def ensure_table(con):
    con.execute("""CREATE TABLE IF NOT EXISTS hybrid_preferences(
        route TEXT NOT NULL, user_id TEXT NOT NULL, name TEXT NOT NULL, value TEXT NOT NULL,
        PRIMARY KEY (route, user_id, name),
        CHECK ((name='preferred_building' AND value IN ('B','C','O','N'))
            OR (name='prefer_sockets' AND value='yes')))""")


def read(con, route, user_id):
    ensure_table(con)
    return dict(con.execute("SELECT name,value FROM hybrid_preferences WHERE route=? AND user_id=?",
                            (route, user_id)))


def describe(preferences):
    labels = []
    if "preferred_building" in preferences:
        labels.append("优先" + preferences["preferred_building"] + "楼")
    if "prefer_sockets" in preferences:
        labels.append("优先有插座记录的房间")
    return "、".join(labels) or "无"


def manage(con, route, user_id, command, arguments):
    if command == "/同意记住":
        if len(arguments) == 2 and arguments[0] == "楼栋" and arguments[1] in BUILDINGS:
            name, value = "preferred_building", arguments[1]
        elif arguments == ["插座", "优先"]:
            name, value = "prefer_sockets", "yes"
        else:
            return {"message": "未保存。" + SAVE_HELP}
        ensure_table(con)
        con.execute("""INSERT INTO hybrid_preferences VALUES(?,?,?,?)
            ON CONFLICT(route,user_id,name) DO UPDATE SET value=excluded.value""",
                    (route, user_id, name, value))
    elif arguments:
        return {"message": "查看或清除偏好时请单独发送命令。"}
    elif command == "/清除偏好":
        ensure_table(con)
        con.execute("DELETE FROM hybrid_preferences WHERE route=? AND user_id=?", (route, user_id))
    prefs = read(con, route, user_id)
    return {"message": "已保存的跨对话偏好：" + describe(prefs) + "。", "preferences": prefs}


def active(preferences, fields):
    # An explicit removal is recorded as a field with a null value and also wins.
    selected = preferences.copy()
    if fields.keys() & {"room", "building", "preferred_building"}:
        selected.pop("preferred_building", None)
    if fields.keys() & {"room", "socket_type", "socket_mode", "socket_min"}:
        selected.pop("prefer_sockets", None)
    return selected


def tie_break(candidate, preferences):
    building = preferences.get("preferred_building")
    return (
        bool(building) and any(leg["building"] != building for leg in candidate["legs"]),
        "prefer_sockets" in preferences and any(s["type"] == "None" or s["exact_count"] == 0
                                                for s in candidate["sockets"]),
    )
