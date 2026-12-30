from app.providers.litellm_provider import resolve_model_for_tier


def test_resolve_model_for_tier():
    assert resolve_model_for_tier("reasoning")
    assert resolve_model_for_tier("fast")
    assert resolve_model_for_tier("coding")
    assert resolve_model_for_tier("unknown", fallback_model="custom-model") == "custom-model"
