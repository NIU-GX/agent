/**
 * 助手回答的 Markdown 渲染管线：markdown-it（关闭 raw html）→ DOMPurify 消毒。
 * 流式期间用轻量实例（不做代码高亮）；final 后用高亮实例统一渲染一次。
 * 代码块在渲染层包一层容器并注入复制按钮，点击行为由视图层事件委托处理。
 */
import DOMPurify from 'dompurify'
import hljs from 'highlight.js'
import MarkdownIt from 'markdown-it'
import type { MarkdownIt as MarkdownItInstance, MarkdownItOptions } from 'markdown-it'

function baseOptions(): MarkdownItOptions {
  return {
    html: false, // 双保险之一：不解析原始 HTML
    linkify: true,
    breaks: true,
  }
}

/** 流式实例：无高亮，反复整段重解析开销最低。 */
const streamingMd = new MarkdownIt(baseOptions())
/** 终态实例：final 后统一高亮一次。 */
const finalMd = new MarkdownIt({
  ...baseOptions(),
  highlight(code, lang) {
    if (lang && hljs.getLanguage(lang)) {
      try {
        return hljs.highlight(code, { language: lang, ignoreIllegals: true }).value
      } catch {
        // 高亮失败退回纯文本
      }
    }
    return '' // 空串让 markdown-it 自行转义输出
  },
})

function escapeHtml(text: string) {
  return text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
}

/** fence 统一包装：语言标签 + 复制按钮 + 默认渲染结果。 */
function withCodeToolbar(md: MarkdownItInstance) {
  const defaultRender =
    md.renderer.rules.fence ||
    ((tokens, idx, options, _env, self) => self.renderToken(tokens, idx, options))
  md.renderer.rules.fence = (tokens, idx, options, env, self) => {
    const token = tokens[idx]
    const lang = (token.info || '').trim().split(/\s+/)[0]
    const label = lang ? `<span class="code-lang">${escapeHtml(lang)}</span>` : '<span class="code-lang"></span>'
    const rendered = defaultRender(tokens, idx, options, env, self)
    return `<div class="code-block-wrap">${label}<button class="code-copy" type="button" title="复制代码">复制</button>${rendered}</div>`
  }
}

withCodeToolbar(streamingMd)
withCodeToolbar(finalMd)

/** 链接一律新开页并隔离来源。 */
function withSafeLinks(md: MarkdownItInstance) {
  const defaultRender =
    md.renderer.rules.link_open ||
    ((tokens, idx, options, _env, self) => self.renderToken(tokens, idx, options))
  md.renderer.rules.link_open = (tokens, idx, options, env, self) => {
    const token = tokens[idx]
    token.attrSet('target', '_blank')
    token.attrSet('rel', 'noopener noreferrer')
    return defaultRender(tokens, idx, options, env, self)
  }
}

withSafeLinks(streamingMd)
withSafeLinks(finalMd)

export function renderMarkdown(text: string, opts: { highlight?: boolean } = {}): string {
  const raw = (opts.highlight ? finalMd : streamingMd).render(text || '')
  return DOMPurify.sanitize(raw, {
    USE_PROFILES: { html: true },
    FORBID_TAGS: ['style', 'form', 'input', 'iframe', 'object', 'embed'],
    FORBID_ATTR: ['onerror', 'onclick', 'onload', 'onmouseover'],
  })
}

/** 取代码块纯文本（复制按钮事件委托用）：向上找容器内的 code 元素。 */
export function codeTextOf(container: HTMLElement | null): string | null {
  if (!container) return null
  const code = container.querySelector('pre code')
  return code ? code.textContent ?? null : null
}
