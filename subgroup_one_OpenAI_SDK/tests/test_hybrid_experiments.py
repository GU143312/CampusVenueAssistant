import sqlite3
import uuid

import pytest
from hybrid_service import HybridService

USER = "fixture-user"
SESSION = "fixture-session"
REQUEST = "12月7日18:30，2人自习半小时"


def chat(service, message, *, session=SESSION, user=USER):
    version = service.snapshot(session, user)["version"]
    return service.turn(session, user, message, version, uuid.uuid4().hex)


@pytest.fixture
def enabled(db, monkeypatch):
    monkeypatch.setenv("CAMPUS_RULE_RETRIEVAL", "tfidf")
    monkeypatch.setenv("CAMPUS_PREFERENCE_MEMORY", "1")
    monkeypatch.setenv("CAMPUS_NOW", "2026-12-07T07:45:00+08:00")
    return HybridService(db, "sdk")


def test_default_off_has_no_profile_table(db, monkeypatch):
    for key in ("CAMPUS_RULE_RETRIEVAL", "CAMPUS_PREFERENCE_MEMORY"):
        monkeypatch.delenv(key, raising=False)
    service = HybridService(db, "sdk")
    assert "clauses" not in chat(service, "/规则 确认")
    assert "preferences" not in chat(service, "/同意记住 楼栋 O")
    with sqlite3.connect(db) as con:
        assert not con.execute("SELECT 1 FROM sqlite_master WHERE name='hybrid_preferences'").fetchone()


def test_consent_allowlist_isolation_and_clear(enabled):
    chat(enabled, REQUEST + "，偏好N楼，最好有插座")
    for attempted in ["/同意记住 人数 2", "/同意记住 日期 12月7日", "/同意记住 楼栋 N 随意原文",
                      "/同意记住 房间 B101", "/同意记住 插座 必须", "/同意记住 资格 实验室"]:
        assert "未保存" in chat(enabled, attempted)["message"]
    assert chat(enabled, "/查看偏好")["preferences"] == {}
    assert not any(item["content"].startswith("/") for item in enabled.snapshot(SESSION, USER)["history"])

    chat(enabled, "/同意记住 楼栋 N")
    chat(enabled, "/同意记住 插座 优先")
    restarted = HybridService(enabled.path, "sdk")
    assert chat(restarted, "/查看偏好", session="fresh-session")["preferences"] == {
        "preferred_building": "N", "prefer_sockets": "yes"}
    assert chat(restarted, "/查看偏好", user="different-user")["preferences"] == {}
    assert chat(HybridService(enabled.path, "langchain"), "/查看偏好")["preferences"] == {}
    chat(restarted, "/同意记住 楼栋 O", user="different-user")
    with sqlite3.connect(enabled.path) as con:
        assert [r[1] for r in con.execute("PRAGMA table_info(hybrid_preferences)")] == [
            "route", "user_id", "name", "value"]
        assert set(con.execute("SELECT name,value FROM hybrid_preferences WHERE user_id=?", (USER,))) == {
            ("preferred_building", "N"), ("prefer_sockets", "yes")}
    assert chat(restarted, "/清除偏好", session="fresh-session")["preferences"] == {}
    assert chat(enabled, "/查看偏好")["preferences"] == {}
    assert chat(enabled, "/查看偏好", user="different-user")["preferences"] == {"preferred_building": "O"}


def test_current_preferences_removals_and_requirements_win(enabled):
    chat(enabled, "/同意记住 楼栋 N")
    chat(enabled, "/同意记住 插座 优先")
    remembered = chat(enabled, REQUEST)
    assert remembered["candidates"][0]["building"] == "N" and not remembered["fields"]["preferred_building"]
    explicit = chat(enabled, "优先C楼")
    assert explicit["candidates"][0]["building"] == "C"
    removed = chat(enabled, "取消楼栋偏好，不需要插座")
    assert "已保存的偏好" not in removed["message"] and not removed["fields"]["preferred_building"]
    hard = chat(enabled, "必须O楼")
    assert {c["building"] for c in hard["candidates"]} == {"O"}
    blocked = chat(enabled, REQUEST + "，预约B404", session="lab-session")
    assert not blocked["action"] and not blocked["candidates"]


def test_switch_off_ignores_existing_preferences(enabled, monkeypatch):
    chat(enabled, "/同意记住 楼栋 N")
    monkeypatch.setenv("CAMPUS_PREFERENCE_MEMORY", "0")
    off = HybridService(enabled.path, "sdk")
    assert "preferences" not in chat(off, "/查看偏好")
    assert chat(off, REQUEST)["candidates"][0]["building"] == "B"
    assert chat(off, "/规则 实验室资格")["clauses"][0]["clause_id"] == "P004"
    assert chat(enabled, "/查看偏好")["preferences"] == {"preferred_building": "N"}


def test_socket_preference_only_breaks_ties_and_can_be_removed(enabled):
    # C304 has no sockets. At this fixture time it comes first by room ID.
    base = chat(enabled, REQUEST + "，必须C楼")
    assert base["candidates"][0]["room_id"] == "C304"
    chat(enabled, "/同意记住 插座 优先")
    ranked = chat(enabled, "重新查询")
    assert ranked["candidates"][0]["sockets"][0]["type"] != "None"
    assert {c["candidate_id"] for c in base["candidates"]} == {c["candidate_id"] for c in ranked["candidates"]}
    removed = chat(enabled, "不需要插座")
    assert removed["candidates"][0]["room_id"] == "C304"


def test_memories_and_citations_never_resolve_ambiguity_or_confirm(enabled):
    unclear = chat(enabled, "12月7日9点，2人自习半小时")
    assert unclear["kind"] == "clarify" and not unclear["action"]
    for command in ("/同意记住 楼栋 N", "/规则 确认"):
        response = chat(enabled, command)
        assert response["version"] == unclear["version"] and response["questions"] == unclear["questions"]
        assert response["fields"] == unclear["fields"] and not response["action"]
    ready = chat(enabled, "晚上")
    assert ready["action"]
    for command in ("/规则 取消", "/查看偏好", "/清除偏好"):
        response = chat(enabled, command)
        assert response["action"] == ready["action"] and response["candidates"] == ready["candidates"]
        assert not response["bookings"]
    candidate = ready["candidates"][0]["candidate_id"]
    args = (ready["action"]["action_id"], ready["version"], candidate)
    with pytest.raises(PermissionError):
        enabled.confirm(SESSION, "different-user", *args)
    assert len(enabled.confirm(SESSION, USER, *args)["bookings"]) == 1


def test_retry_old_save_after_clear_does_not_resurrect_preference(enabled):
    payload = (SESSION, USER, "/同意记住 楼栋 O", 0, "retry-request")
    enabled.turn(*payload)
    chat(enabled, "/清除偏好")
    enabled.turn(*payload)
    assert chat(enabled, "/查看偏好")["preferences"] == {}
