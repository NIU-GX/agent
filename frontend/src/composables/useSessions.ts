/**
 * 服务端会话列表状态：拉取 / 失效重取 / 改名 / 删除。
 * localStorage 不再作为历史来源，仅存「最近活跃 sessionId」用于刷新恢复。
 */
import { ref } from 'vue'
import {
  deleteChatSession,
  listChatSessions,
  renameChatSession,
  type ChatSessionSummary,
} from '../api/chat'

export const LAST_SESSION_KEY = 'agent.chat.lastSession'

export const sessions = ref<ChatSessionSummary[]>([])
export const sessionsLoading = ref(false)
export const sessionsError = ref('')

let loadedOnce = false

export function lastActiveSessionId(): string | null {
  try {
    return localStorage.getItem(LAST_SESSION_KEY) || null
  } catch {
    return null
  }
}

export function rememberActiveSession(sessionId: string | null) {
  try {
    if (sessionId) localStorage.setItem(LAST_SESSION_KEY, sessionId)
    else localStorage.removeItem(LAST_SESSION_KEY)
  } catch {
    // 存储不可用时跳过
  }
}

export async function refreshSessions(force = false) {
  if (sessionsLoading.value) return
  if (loadedOnce && !force) return
  sessionsLoading.value = true
  sessionsError.value = ''
  try {
    sessions.value = await listChatSessions()
    loadedOnce = true
  } catch (error) {
    sessionsError.value = String(error)
  } finally {
    sessionsLoading.value = false
  }
}

/** 本轮对话落库后调用：强制重取列表（新会话入列 / 追问刷新排序）。 */
export function invalidateSessions() {
  loadedOnce = false
  void refreshSessions(true)
}

export async function renameSession(sessionId: string, title: string) {
  const updated = await renameChatSession(sessionId, title)
  const idx = sessions.value.findIndex((item) => item.id === sessionId)
  if (idx >= 0 && updated) sessions.value[idx] = updated
  return updated
}

export async function removeSession(sessionId: string) {
  await deleteChatSession(sessionId)
  sessions.value = sessions.value.filter((item) => item.id !== sessionId)
  if (lastActiveSessionId() === sessionId) rememberActiveSession(null)
}
