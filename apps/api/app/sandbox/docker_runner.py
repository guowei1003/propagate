from __future__ import annotations

import asyncio
from pathlib import Path

from app.config import get_settings


class DockerRunner:
    def __init__(self) -> None:
        self.settings = get_settings()

    async def run(
        self,
        workspace: Path,
        command: list[str],
        timeout_sec: int,
        image: str | None = None,
    ) -> dict:
        selected_image = image or self.settings.sandbox_python_image
        docker_cmd = [
            "docker",
            "run",
            "--rm",
            "--network",
            "none",
            "--cpus",
            str(self.settings.default_sandbox_cpu_limit),
            "--memory",
            f"{self.settings.default_sandbox_memory_limit_mb}m",
            "-v",
            f"{workspace}:/workspace",
            selected_image,
            *command,
        ]
        try:
            proc = await asyncio.create_subprocess_exec(
                *docker_cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except FileNotFoundError:
            return {
                "status": "failed",
                "summary": "docker command not available",
                "stdout": "",
                "stderr": "docker command not found",
                "exit_code": None,
                "image": selected_image,
                "artifacts": [],
            }

        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout_sec)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            return {
                "status": "failed",
                "summary": "sandbox execution timed out",
                "stdout": "",
                "stderr": "timeout",
                "exit_code": None,
                "image": selected_image,
                "artifacts": [],
            }

        status = "completed" if proc.returncode == 0 else "failed"
        return {
            "status": status,
            "summary": f"command exited with {proc.returncode}",
            "stdout": stdout.decode("utf-8", errors="replace"),
            "stderr": stderr.decode("utf-8", errors="replace"),
            "exit_code": proc.returncode,
            "image": selected_image,
            "artifacts": [],
        }

    async def run_qa_check(
        self,
        workspace: Path,
        script_path: str = "/workspace/qa_check.py",
        timeout_sec: int = 120,
    ) -> dict:
        """Run a Playwright-based QA check inside the configured QA runner image."""
        return await self.run(
            workspace=workspace,
            command=["python", script_path],
            timeout_sec=timeout_sec,
            image=self.settings.sandbox_qa_image,
        )
