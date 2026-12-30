from tool import run


def test_web_scaffold_generates_sections():
    result = run(title="Propagate", subtitle="Agent Studio", sections=["简介", "特性"])
    assert "Propagate" in result["html"]
    assert "Agent Studio" in result["html"]
    assert "简介" in result["html"]
    assert "特性" in result["html"]
    assert "2 个区块" in result["summary"]
