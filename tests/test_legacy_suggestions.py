from pucaibot.services.suggestion.live import _item


def test_suggestion_flags_follow_author_and_admin():
    row = {
        "id": 7,
        "user_id": 3,
        "username": "210744436",
        "display_name": "Maosen.Lian",
        "content": "建议13333",
        "status": "pending",
        "created_at": None,
        "updated_at": None,
    }
    owner = _item({"id": "210744436", "username": "210744436", "role": "user"}, row)
    assert owner["can_edit"] is True
    assert owner["can_delete"] is False
    admin = _item({"id": "210744436", "username": "210744436", "role": "admin"}, row)
    assert admin["can_set_status"] is True
    assert admin["display_name"] == "Maosen.Lian"
