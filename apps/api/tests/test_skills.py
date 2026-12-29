import pytest

from app.skills.creator import SkillCreator
from app.skills.registry import SkillRegistry
from app.skills.safety import check_skill_safety


class FakeRunner:
    def __init__(self, status: str, summary: str = "command exited with 0"):
        self.status = status
        self.summary = summary

    async def run(self, workspace, command, timeout_sec, image=None):  # noqa: ARG002
        return {
            "status": self.status,
            "summary": self.summary,
            "stdout": "1 passed" if self.status == "completed" else "1 failed",
            "stderr": "",
        }


class FlakyThenPassRunner:
    def __init__(self, fail_times: int = 1):
        self.calls = 0
        self.fail_times = fail_times

    async def run(self, workspace, command, timeout_sec, image=None):  # noqa: ARG002
        self.calls += 1
        ok = self.calls > self.fail_times
        return {
            "status": "completed" if ok else "failed",
            "summary": "exit 0" if ok else "exit 1",
            "stdout": "1 passed" if ok else "",
            "stderr": "" if ok else "AssertionError: bad output",
        }


def test_safety_check_blocks_dangerous_code_and_missing_run():
    bad = check_skill_safety("import os\nos.system('rm -rf /')\n")
    assert bad.passed is False
    assert any("run" in issue for issue in bad.issues)
    assert any("os.system" in issue or "rm -rf" in issue for issue in bad.issues)


def test_safety_check_accepts_clean_skill():
    good = check_skill_safety("def run(text: str = '') -> dict:\n    return {'upper': text.upper()}\n")
    assert good.passed is True
    assert good.issues == []


def test_registry_loads_builtin_and_searches(tmp_path):
    registry = SkillRegistry(base_dir=tmp_path / "skills")
    skills = registry.list_skills()
    assert any(item.metadata.skill_id == "web_scaffold" for item in skills)

    hits = registry.search_skills("响应式官网 html", top_k=3, threshold=0.1)
    assert len(hits) >= 1
    assert hits[0].skill.skill_id == "web_scaffold"
    assert hits[0].matched is True


@pytest.mark.asyncio
async def test_creator_rejects_unsafe_and_failing_skills(tmp_path):
    registry = SkillRegistry(base_dir=tmp_path / "skills")
    creator = SkillCreator(registry=registry, runner=FakeRunner(status="completed"))
    unsafe = await creator.create_and_register(
        skill_id="unsafe_demo",
        skill_md="# Unsafe",
        tool_code="def run():\n    eval('1+1')\n    return {}\n",
        test_code="def test_ok():\n    assert True\n",
    )
    assert unsafe.created is False
    assert unsafe.status == "rejected_safety"
    assert registry.get_skill("unsafe_demo") is None

    failing_creator = SkillCreator(registry=registry, runner=FakeRunner(status="failed", summary="exit 1"))
    failed = await failing_creator.create_and_register(
        skill_id="failing_demo",
        skill_md="# Failing",
        tool_code="def run():\n    return {'ok': True}\n",
        test_code="def test_fail():\n    assert False\n",
    )
    assert failed.created is False
    assert failed.status == "failed_tests"
    assert registry.get_skill("failing_demo") is None


@pytest.mark.asyncio
async def test_creator_auto_repairs_across_attempts(tmp_path):
    registry = SkillRegistry(base_dir=tmp_path / "skills")
    runner = FlakyThenPassRunner(fail_times=2)
    creator = SkillCreator(registry=registry, runner=runner)

    repair_calls = []

    async def repair_fn(tool_code: str, test_code: str, diagnostics: str):
        repair_calls.append(diagnostics)
        return tool_code, test_code

    result = await creator.create_and_register(
        skill_id="auto_fixed_skill",
        skill_md="---\nname: Auto Fixed\ndescription: Auto repair demo\n---\n",
        tool_code="def run():\n    return {'ok': True}\n",
        test_code="def test_ok():\n    assert True\n",
        repair_fn=repair_fn,
    )
    assert result.created is True
    assert result.verified is True
    assert result.attempts == 3
    assert len(repair_calls) == 2


@pytest.mark.asyncio
async def test_creator_registers_verified_skill(tmp_path):
    registry = SkillRegistry(base_dir=tmp_path / "skills")
    creator = SkillCreator(registry=registry, runner=FakeRunner(status="completed"))
    result = await creator.create_and_register(
        skill_id="seo_meta_gen",
        skill_md="---\nname: SEO Meta 生成\ndescription: 生成标题与描述 meta 标签\ntags: [seo, meta]\n---\n",
        tool_code="def run(title='Demo'):\n    return {'meta': f'<title>{title}</title>'}\n",
        test_code="from tool import run\ndef test_meta():\n    assert '<title>A</title>' in run('A')['meta']\n",
    )
    assert result.created is True
    assert result.verified is True
    assert result.status == "registered"
    assert registry.get_skill("seo_meta_gen") is not None


@pytest.mark.asyncio
async def test_skills_api_endpoints(client):
    list_res = await client.get("/api/v1/skills")
    assert list_res.status_code == 200
    assert any(item["metadata"]["skill_id"] == "web_scaffold" for item in list_res.json())

    search_res = await client.post("/api/v1/skills/search", json={"query": "响应式官网", "threshold": 0.1})
    assert search_res.status_code == 200
    payload = search_res.json()
    assert payload["matched"] is True
    assert payload["hits"][0]["skill"]["skill_id"] == "web_scaffold"
