/**
 * 三态主题（system / light / dark）。
 * 首帧前的 bootstrap 见 index.html；本模块负责运行时读写与系统偏好监听。
 * 应用主题时同时写 data-theme 属性与 Element Plus 官方暗色所需的 html.dark。
 */
import { ref } from 'vue'

export type ThemePreference = 'system' | 'light' | 'dark'

const STORAGE_KEY = 'agent.theme'

function readPreference(): ThemePreference {
  try {
    const value = localStorage.getItem(STORAGE_KEY)
    if (value === 'light' || value === 'dark') return value
  } catch {
    // storage 不可用时按 system 处理
  }
  return 'system'
}

export const themePreference = ref<ThemePreference>(readPreference())

const media = typeof window !== 'undefined' ? window.matchMedia('(prefers-color-scheme: dark)') : null

function applyEffective() {
  const pref = themePreference.value
  const effective = pref === 'system' ? (media?.matches ? 'dark' : 'light') : pref
  const root = document.documentElement
  root.setAttribute('data-theme', effective)
  root.classList.toggle('dark', effective === 'dark')
}

/** 当前实际生效的主题（供控件展示 system 态解析结果）。 */
export function effectiveTheme(): 'light' | 'dark' {
  if (themePreference.value === 'system') return media?.matches ? 'dark' : 'light'
  return themePreference.value
}

/** 系统偏好解析结果（与当前设置无关）。 */
export function systemTheme(): 'light' | 'dark' {
  return media?.matches ? 'dark' : 'light'
}

export function setThemePreference(value: ThemePreference) {
  themePreference.value = value
  try {
    if (value === 'system') localStorage.removeItem(STORAGE_KEY)
    else localStorage.setItem(STORAGE_KEY, value)
  } catch {
    // 忽略持久化失败，内存态仍生效
  }
  applyEffective()
}

media?.addEventListener('change', () => {
  if (themePreference.value === 'system') applyEffective()
})

applyEffective()
