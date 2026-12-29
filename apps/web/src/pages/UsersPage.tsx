import { FormEvent, useEffect, useState } from "react";
import { api, setAccessToken } from "../lib/api";

type UserItem = {
  id: string;
  username: string;
  display_name: string;
  role: string;
  is_active: boolean;
  created_at: string | null;
};

type MeInfo = {
  actor_id: string;
  username: string;
  display_name: string;
  role: string;
  authenticated: boolean;
};

export function UsersPage() {
  const [me, setMe] = useState<MeInfo | null>(null);
  const [users, setUsers] = useState<UserItem[]>([]);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [loginUser, setLoginUser] = useState("");
  const [loginPass, setLoginPass] = useState("");
  const [newUsername, setNewUsername] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [newRole, setNewRole] = useState<"admin" | "operator" | "viewer">("operator");

  async function load() {
    try {
      const current = await api.getMe();
      setMe(current);
      if (current.role === "admin") {
        const list = await api.listUsers();
        setUsers(list);
      } else {
        setUsers([]);
      }
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载用户信息失败");
    }
  }

  useEffect(() => {
    void load();
  }, []);

  async function handleLogin(event: FormEvent) {
    event.preventDefault();
    setMessage(null);
    setError(null);
    try {
      const res = await api.login({ username: loginUser, password: loginPass });
      setAccessToken(res.access_token);
      setLoginPass("");
      setMessage("登录成功。");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "登录失败");
    }
  }

  async function handleBootstrap() {
    setMessage(null);
    setError(null);
    try {
      const res = await api.bootstrapAdmin({
        username: loginUser || "admin",
        password: loginPass,
        display_name: loginUser || "Administrator",
      });
      setAccessToken(res.access_token);
      setLoginPass("");
      setMessage("管理员账号初始化并登录成功。");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "初始化管理员失败");
    }
  }

  async function handleLogout() {
    await api.logout();
    setAccessToken(null);
    setMessage("已退出登录。");
    await load();
  }

  async function handleCreateUser(event: FormEvent) {
    event.preventDefault();
    setMessage(null);
    setError(null);
    try {
      await api.createUser({
        username: newUsername,
        password: newPassword,
        role: newRole,
      });
      setNewUsername("");
      setNewPassword("");
      setMessage("用户创建成功。");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "创建用户失败");
    }
  }

  async function handleToggleActive(user: UserItem) {
    await api.updateUser(user.id, { is_active: !user.is_active });
    await load();
  }

  async function handleRoleChange(user: UserItem, role: "admin" | "operator" | "viewer") {
    await api.updateUser(user.id, { role });
    await load();
  }

  return (
    <section className="card">
      <div className="section-heading">
        <div>
          <p className="eyebrow">Identity &amp; Access</p>
          <h3>用户管理与 RBAC 鉴权</h3>
          <p className="muted">使用 Bearer 会话 Token 管理 admin / operator / viewer 角色与访问权限。</p>
        </div>
        {me?.authenticated && (
          <button type="button" className="button button--ghost" onClick={() => void handleLogout()}>
            退出登录
          </button>
        )}
      </div>

      {me && (
        <div className="agent-card" style={{ marginBottom: "1rem" }}>
          <h4>当前身份</h4>
          <p className="muted">
            用户：{me.display_name}（{me.username}） · 角色：<span className="pill">{me.role}</span> · 状态：
            {me.authenticated ? "已通过会话 Token 认证" : "本地开发模式（未启用强制认证）"}
          </p>
        </div>
      )}

      {error && <p className="error">{error}</p>}
      {message && <p className="muted" style={{ marginBottom: "0.75rem" }}>{message}</p>}

      {!me?.authenticated && (
        <div className="agent-card" style={{ marginBottom: "1rem" }}>
          <h4>登录 / 首次初始化管理员</h4>
          <form onSubmit={handleLogin} className="tag-row" style={{ gap: "0.5rem", marginTop: "0.5rem", flexWrap: "wrap" }}>
            <input
              type="text"
              placeholder="用户名"
              value={loginUser}
              onChange={(e) => setLoginUser(e.target.value)}
              style={{ padding: "0.5rem 0.75rem", borderRadius: "6px", border: "1px solid var(--border, #d1d5db)" }}
            />
            <input
              type="password"
              placeholder="密码（初始化至少 6 位）"
              value={loginPass}
              onChange={(e) => setLoginPass(e.target.value)}
              style={{ padding: "0.5rem 0.75rem", borderRadius: "6px", border: "1px solid var(--border, #d1d5db)" }}
            />
            <button type="submit" className="pill" style={{ cursor: "pointer" }}>
              登录
            </button>
            <button type="button" className="pill" style={{ cursor: "pointer" }} onClick={() => void handleBootstrap()}>
              首次初始化管理员
            </button>
          </form>
        </div>
      )}

      {me?.role === "admin" && (
        <>
          <div className="agent-card" style={{ marginBottom: "1rem" }}>
            <h4>新增用户</h4>
            <form onSubmit={handleCreateUser} className="tag-row" style={{ gap: "0.5rem", marginTop: "0.5rem", flexWrap: "wrap" }}>
              <input
                type="text"
                placeholder="用户名"
                value={newUsername}
                onChange={(e) => setNewUsername(e.target.value)}
                required
                style={{ padding: "0.5rem 0.75rem", borderRadius: "6px", border: "1px solid var(--border, #d1d5db)" }}
              />
              <input
                type="password"
                placeholder="初始密码（至少 6 位）"
                value={newPassword}
                onChange={(e) => setNewPassword(e.target.value)}
                required
                style={{ padding: "0.5rem 0.75rem", borderRadius: "6px", border: "1px solid var(--border, #d1d5db)" }}
              />
              <select
                value={newRole}
                onChange={(e) => setNewRole(e.target.value as "admin" | "operator" | "viewer")}
                style={{ padding: "0.5rem 0.75rem", borderRadius: "6px", border: "1px solid var(--border, #d1d5db)" }}
              >
                <option value="operator">operator</option>
                <option value="viewer">viewer</option>
                <option value="admin">admin</option>
              </select>
              <button type="submit" className="pill" style={{ cursor: "pointer" }}>
                创建用户
              </button>
            </form>
          </div>

          <div className="agent-card">
            <h4>用户列表（{users.length}）</h4>
            <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.85rem", marginTop: "0.5rem" }}>
              <thead>
                <tr style={{ textAlign: "left", borderBottom: "1px solid var(--border, #e5e7eb)" }}>
                  <th style={{ padding: "0.4rem" }}>用户名</th>
                  <th style={{ padding: "0.4rem" }}>显示名</th>
                  <th style={{ padding: "0.4rem" }}>角色</th>
                  <th style={{ padding: "0.4rem" }}>状态</th>
                  <th style={{ padding: "0.4rem" }}>操作</th>
                </tr>
              </thead>
              <tbody>
                {users.map((u) => (
                  <tr key={u.id} style={{ borderBottom: "1px solid var(--border, #f3f4f6)" }}>
                    <td style={{ padding: "0.4rem", fontFamily: "monospace" }}>{u.username}</td>
                    <td style={{ padding: "0.4rem" }}>{u.display_name}</td>
                    <td style={{ padding: "0.4rem" }}>
                      <select
                        value={u.role}
                        onChange={(e) => void handleRoleChange(u, e.target.value as "admin" | "operator" | "viewer")}
                      >
                        <option value="admin">admin</option>
                        <option value="operator">operator</option>
                        <option value="viewer">viewer</option>
                      </select>
                    </td>
                    <td style={{ padding: "0.4rem" }}>{u.is_active ? "启用" : "停用"}</td>
                    <td style={{ padding: "0.4rem" }}>
                      <button type="button" className="pill" style={{ cursor: "pointer" }} onClick={() => void handleToggleActive(u)}>
                        {u.is_active ? "停用" : "启用"}
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </section>
  );
}
