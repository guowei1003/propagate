import { FormEvent, useEffect, useState } from "react";
import { api } from "../lib/api";
import type { SkillRecord, SkillSearchResponse } from "../lib/types";

export function SkillsPage() {
  const [skills, setSkills] = useState<SkillRecord[]>([]);
  const [query, setQuery] = useState("");
  const [searchResult, setSearchResult] = useState<SkillSearchResponse | null>(null);
  const [selectedSkill, setSelectedSkill] = useState<SkillRecord | null>(null);
  const [loading, setLoading] = useState(false);

  const loadSkills = async () => {
    setLoading(true);
    try {
      const data = await api.listSkills();
      setSkills(data);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadSkills();
  }, []);

  const handleSearch = async (event: FormEvent) => {
    event.preventDefault();
    if (!query.trim()) {
      setSearchResult(null);
      return;
    }
    const result = await api.searchSkills({ query: query.trim(), top_k: 5 });
    setSearchResult(result);
  };

  return (
    <section className="card">
      <div className="section-heading">
        <div>
          <p className="eyebrow">Self-Evolving Library</p>
          <h3>自进化技能库</h3>
          <p className="muted">遵循「先检索、后生成、再沙盒自测、最后入库」原则，所有沉淀技能均通过静态安全检查。</p>
        </div>
        <span className="pill">{skills.length} 个技能</span>
      </div>

      <form onSubmit={handleSearch} className="tag-row" style={{ marginBottom: "1rem", gap: "0.5rem" }}>
        <input
          type="text"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="输入能力描述进行语义检索，例如：生成响应式官网骨架"
          style={{ flex: 1, minWidth: "240px", padding: "0.55rem 0.75rem", borderRadius: "8px", border: "1px solid var(--border, #d1d5db)" }}
        />
        <button type="submit" className="pill" style={{ cursor: "pointer" }}>
          语义检索
        </button>
        {searchResult && (
          <button
            type="button"
            className="pill"
            onClick={() => {
              setQuery("");
              setSearchResult(null);
            }}
            style={{ cursor: "pointer" }}
          >
            重置
          </button>
        )}
      </form>

      {searchResult && (
        <div
          className="agent-card"
          style={{
            marginBottom: "1rem",
            borderLeft: searchResult.matched ? "4px solid #16a34a" : "4px solid #d97706",
          }}
        >
          <p style={{ margin: 0 }}>
            <strong>{searchResult.matched ? "命中可复用技能" : "未命中高相似度技能"}</strong>（最高相似度{" "}
            {(searchResult.best_score * 100).toFixed(1)}%）— {searchResult.recommendation}
          </p>
        </div>
      )}

      {loading ? (
        <p className="muted">正在加载技能列表...</p>
      ) : skills.length === 0 ? (
        <p className="muted">当前技能库为空。</p>
      ) : (
        <div className="agent-grid">
          {skills.map((record) => {
            const { metadata } = record;
            const hit = searchResult?.hits.find((item) => item.skill.skill_id === metadata.skill_id);
            return (
              <article
                key={metadata.skill_id}
                className="agent-card"
                style={{ cursor: "pointer" }}
                onClick={() => setSelectedSkill(record)}
              >
                <div className="agent-card__header">
                  <div>
                    <h4>{metadata.name}</h4>
                    <p>{metadata.skill_id}</p>
                  </div>
                  <span className="pill">
                    {metadata.verified ? "已沙盒验证" : "待验证"}
                  </span>
                </div>
                <p style={{ marginTop: "0.5rem" }}>{metadata.description}</p>
                <div className="tag-row">
                  {metadata.tags.map((tag) => (
                    <span className="tag" key={tag}>
                      {tag}
                    </span>
                  ))}
                  {hit && (
                    <span className="pill">
                      相似度 {(hit.score * 100).toFixed(0)}%
                    </span>
                  )}
                </div>
                <p className="muted">
                  v{metadata.version} · 来源: {metadata.source} · {record.has_tests ? "含单元测试" : "无测试"}
                </p>
              </article>
            );
          })}
        </div>
      )}

      {selectedSkill && (
        <div className="agent-card" style={{ marginTop: "1rem" }}>
          <div className="agent-card__header">
            <div>
              <h4>{selectedSkill.metadata.name} — SKILL.md</h4>
              <p className="muted">{selectedSkill.path}</p>
            </div>
            <button type="button" className="pill" onClick={() => setSelectedSkill(null)} style={{ cursor: "pointer" }}>
              关闭详情
            </button>
          </div>
          <pre style={{ whiteSpace: "pre-wrap", fontSize: "0.85rem", marginTop: "0.75rem" }}>
            {selectedSkill.skill_md}
          </pre>
        </div>
      )}
    </section>
  );
}
