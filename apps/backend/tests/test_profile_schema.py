from app.profile.service import _inferred_needs


def test_profile_serialization_converts_canonical_inference_to_public_dto():
    needs = _inferred_needs(
        [
            {
                "key": "food_preference",
                "value": "喜欢清淡口味",
                "evidence_ids": ["msg_1"],
            }
        ]
    )

    assert len(needs) == 1
    assert needs[0].title == "食物偏好"
    assert needs[0].description == "喜欢清淡口味"
    assert needs[0].source == "基于对话证据的待确认推测"
    assert needs[0].evidence_refs == ["msg_1"]
    assert needs[0].updated_at is None
    assert needs[0].state == "pending_confirmation"
