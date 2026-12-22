from pucaibot.services.agent.onsite import (
    execute_plan,
    fallback_answer,
    group_rows,
    heuristic_plan,
    parse_plan_text,
    settle_answer,
)


def _rows():
    return [
        {
            "filename": "webs.zip",
            "download_url": "/api/onsite/images/dl/webs.zip",
            "note": {"guid": "abc", "项目": "国有铁路", "现场版本": "4.3.00.010", "描述": "媒体建连失败", "操作时间": "2026-10-01"},
        },
        {
            "filename": "webs-extra.zip",
            "download_url": "/api/onsite/images/dl/webs-extra.zip",
            "note": {"guid": "abc", "项目": "国有铁路", "现场版本": "4.3.00.010", "描述": "媒体建连失败", "操作时间": "2026-10-01"},
        },
        {
            "filename": "other.zip",
            "download_url": "/api/onsite/images/dl/other.zip",
            "note": {"guid": "zzz", "项目": "其他", "现场版本": "1.0", "描述": "无关", "操作时间": "2026-09-01"},
        },
    ]


def test_plan_keeps_the_question_and_version():
    plan = heuristic_plan("4.3.00.010 有哪些镜像")
    assert plan.intent == "locate"
    assert plan.queries[0] == "4.3.00.010 有哪些镜像"
    assert "4.3.00.010" in plan.queries
    assert plan.site_version == "4.3.00.010"


def test_plan_does_not_cut_the_project_name():
    plan = heuristic_plan("福建海警项目相关镜像")
    assert plan.intent == "locate"
    assert plan.queries == ["福建海警项目相关镜像"]


def test_plan_text_overrides_intent():
    base = heuristic_plan("媒体建连失败")
    plan = parse_plan_text("INTENT: enumerate\nPROJECT: 国有铁路\nQUERIES: 媒体建连", base)
    assert plan.intent == "enumerate"
    assert plan.project == "国有铁路"
    assert plan.queries[0] == "媒体建连失败"
    assert "媒体建连" in plan.queries


def test_question_uses_the_catalog_project_it_contains():
    from pucaibot.services.agent.onsite import fill_slots_from_question

    plan = heuristic_plan("福建海警项目相关镜像")
    plan = fill_slots_from_question(
        plan,
        {"项目": ["福建海警", "福建", "福建司法厅"]},
        "福建海警项目相关镜像",
    )
    assert plan.project == "福建海警"

    def fetch(query):
        if query.get("project") == "福建海警" or query.get("q") == "福建海警":
            return {
                "images": [
                    {
                        "filename": "ms_patch.tar",
                        "note": {"guid": "g1", "项目": "福建海警", "描述": "呼叫业务"},
                    }
                ],
                "total": 1,
                "page": 1,
                "pages": 1,
            }
        return {"images": [], "total": 0, "page": 1, "pages": 0}

    name, payload = execute_plan(plan, fetch)
    assert name == "search_onsite"
    assert payload["returned"] == 1
    assert payload["items"][0]["filename"] == "ms_patch.tar"
    from pucaibot.services.agent.onsite import apply_vocabulary

    base = heuristic_plan("福建海警项目相关镜像")
    plan = parse_plan_text("INTENT: locate\nPROJECT: 福建海警项目\nQUERIES: 福建海警", base)
    plan = apply_vocabulary(plan, {"项目": ["福建海警", "福建司法厅"], "现场版本": []})
    assert plan.project == "福建海警"
    assert plan.queries[0] == "福建海警项目相关镜像"


def test_group_rows_merges_same_guid():
    entries = group_rows(_rows()[:2])
    assert len(entries) == 1
    assert entries[0]["fields"]["guid"] == "abc"
    assert [item["filename"] for item in entries[0]["files"]] == ["webs.zip", "webs-extra.zip"]


def test_enumerate_uses_real_total_and_locate_falls_back():
    def fetch(query):
        if query.get("project") == "没有":
            return {"images": [], "total": 0, "page": 1, "pages": 0}
        if query.get("project") == "国有铁路" or query.get("q") == "媒体建连":
            return {"images": _rows()[:2], "total": 1, "page": 1, "pages": 1}
        return {"images": [], "total": 0, "page": 1, "pages": 0}

    listed = heuristic_plan("国有铁路有哪些")
    listed.intent = "enumerate"
    listed.project = "国有铁路"
    listed.queries = ["国有铁路"]
    name, payload = execute_plan(listed, fetch)
    assert name == "list_onsite_entries"
    assert payload["total_matched"] == 1
    assert payload["items"][0]["filename"] == "webs.zip"

    missed = heuristic_plan("没有的项目有哪些")
    missed.intent = "enumerate"
    missed.project = "没有"
    missed.queries = ["媒体建连"]
    name, payload = execute_plan(missed, fetch)
    assert name == "search_onsite"
    assert payload["returned"] == 1


def test_absence_does_not_hide_hits():
    payload = {"items": group_rows(_rows()[:1]), "total_matched": 1, "returned": 1}
    denied = "我这边目前没有 4.3.00.010 版本的镜像说明文档，请把内容贴过来。"
    assert "webs.zip" in settle_answer(denied, payload)
    assert "webs.zip" in fallback_answer(payload)
    assert settle_answer("采用条目 webs.zip", payload) == "采用条目 webs.zip"
    assert settle_answer("随便写的", {"items": [], "total_matched": 0}) == "当前资料中未查询到相关内容"


def test_version_enumerate_falls_back_to_text_match():
    calls = []

    def fetch(query):
        calls.append(dict(query))
        if query.get("q") == "4.3.00.010":
            return {"images": _rows()[:2], "total": 1, "page": 1, "pages": 1}
        return {"images": [], "total": 0, "page": 1, "pages": 0}

    plan = heuristic_plan("4.3.00.010 有哪些镜像")
    plan.intent = "enumerate"
    name, payload = execute_plan(plan, fetch)
    assert name == "list_onsite_entries"
    assert payload["returned"] == 1
    assert calls[-1]["q"] == "4.3.00.010"
