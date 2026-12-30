---
skill_id: web_scaffold
name: 响应式网页脚手架
description: 生成语义化、移动端友好的单页 HTML/CSS 响应式骨架，包含导航栏、主体区块和页脚。
tags:
  - web
  - html
  - tailwind
  - scaffold
triggers:
  - 生成响应式官网
  - 创建网页骨架
  - 搭建 landing page
version: 1.0.0
verified: true
source: builtin
input_schema:
  title: string
  subtitle: string
  sections: array
output_schema:
  html: string
  summary: string
---

# 响应式网页脚手架

用于快速生成结构清晰、无外部强依赖的响应式单页 HTML 骨架，供前端研发与 QA 代理在此基础上继续扩展与验证。
