import { useEffect, useMemo, useState } from "react";
import { AgentCatalogPage } from "./pages/AgentCatalogPage";
import { AuditLogsPage } from "./pages/AuditLogsPage";
import { EvalsPage } from "./pages/EvalsPage";
import { ProfilesPage } from "./pages/ProfilesPage";
import { RunDetailPage } from "./pages/RunDetailPage";
import { SettingsPage } from "./pages/SettingsPage";
import { SkillsPage } from "./pages/SkillsPage";
import { TaskInboxPage } from "./pages/TaskInboxPage";
import { UsersPage } from "./pages/UsersPage";

type ThemeMode = "system" | "light" | "dark";

type Route =
  | { page: "tasks" }
  | { page: "run"; taskId: string; runId: string }
  | { page: "profiles" }
  | { page: "agents" }
  | { page: "skills" }
  | { page: "audit" }
  | { page: "users" }
  | { page: "settings" }
  | { page: "evals" };

function parseRoute(): Route {
  const hash = window.location.hash.replace(/^#/, "") || "/tasks";
  const parts = hash.split("/").filter(Boolean);
  if (parts[0] === "tasks" && parts[1] && parts[2] === "runs" && parts[3]) {
    return { page: "run", taskId: parts[1], runId: parts[3] };
  }
  if (parts[0] === "profiles") return { page: "profiles" };
  if (parts[0] === "agents") return { page: "agents" };
  if (parts[0] === "skills") return { page: "skills" };
  if (parts[0] === "audit") return { page: "audit" };
  if (parts[0] === "users") return { page: "users" };
  if (parts[0] === "settings") return { page: "settings" };
  if (parts[0] === "evals") return { page: "evals" };
  return { page: "tasks" };
}

export function App() {
  const [route, setRoute] = useState<Route>(parseRoute);
  const [theme, setTheme] = useState<ThemeMode>(() => {
    const saved = window.localStorage.getItem("propagate.theme");
    return saved === "light" || saved === "dark" ? saved : "system";
  });

  useEffect(() => {
    const handler = () => setRoute(parseRoute());
    window.addEventListener("hashchange", handler);
    return () => window.removeEventListener("hashchange", handler);
  }, []);

  useEffect(() => {
    window.localStorage.setItem("propagate.theme", theme);
    if (theme === "system") {
      document.documentElement.removeAttribute("data-theme");
    } else {
      document.documentElement.setAttribute("data-theme", theme);
    }
  }, [theme]);

  const title = useMemo(() => {
    switch (route.page) {
      case "run":
        return "运行监督台";
      case "profiles":
        return "环境配置";
      case "agents":
        return "角色仓库";
      case "skills":
        return "技能仓库";
      case "audit":
        return "审计日志";
      case "users":
        return "用户管理";
      case "settings":
        return "系统配置";
      case "evals":
        return "评估场景";
      default:
        return "任务收件箱";
    }
  }, [route]);

  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand">
          <span className="brand__eyebrow">Control Plane</span>
          <h1>Propagate</h1>
          <p>目标、计划、审批、审计与沙盒执行统一管控。</p>
        </div>
        <nav className="nav">
          <a href="#/tasks" className={route.page === "tasks" || route.page === "run" ? "is-active" : ""}>
            任务
          </a>
          <a href="#/agents" className={route.page === "agents" ? "is-active" : ""}>
            角色仓库
          </a>
          <a href="#/skills" className={route.page === "skills" ? "is-active" : ""}>
            技能仓库
          </a>
          <a href="#/audit" className={route.page === "audit" ? "is-active" : ""}>
            审计日志
          </a>
          <a href="#/profiles" className={route.page === "profiles" ? "is-active" : ""}>
            环境
          </a>
          <a href="#/users" className={route.page === "users" ? "is-active" : ""}>
            用户管理
          </a>
          <a href="#/settings" className={route.page === "settings" ? "is-active" : ""}>
            系统配置
          </a>
          <a href="#/evals" className={route.page === "evals" ? "is-active" : ""}>
            评估
          </a>
        </nav>
      </aside>
      <main className="main">
        <header className="topbar">
          <div>
            <p className="eyebrow">Propagate Console</p>
            <h2>{title}</h2>
          </div>
          <div className="topbar__meta">
            <select
              aria-label="主题切换"
              className="pill"
              value={theme}
              onChange={(e) => setTheme(e.target.value as ThemeMode)}
              style={{ cursor: "pointer" }}
            >
              <option value="system">主题：跟随系统</option>
              <option value="light">主题：浅色</option>
              <option value="dark">主题：深色</option>
            </select>
            <span className="pill">API /api/v1</span>
            <span className="pill">Hook Guard</span>
          </div>
        </header>

        {route.page === "tasks" && <TaskInboxPage />}
        {route.page === "run" && <RunDetailPage taskId={route.taskId} runId={route.runId} />}
        {route.page === "profiles" && <ProfilesPage />}
        {route.page === "agents" && <AgentCatalogPage />}
        {route.page === "skills" && <SkillsPage />}
        {route.page === "audit" && <AuditLogsPage />}
        {route.page === "users" && <UsersPage />}
        {route.page === "settings" && <SettingsPage />}
        {route.page === "evals" && <EvalsPage />}
      </main>
    </div>
  );
}
