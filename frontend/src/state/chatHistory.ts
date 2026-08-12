import { ref } from 'vue'

export type ChatHistoryItem = {
  sessionId: string
  title: string
  question: string
  answer: string
  updatedAt: number
}

const STORAGE_KEY = 'agent.chat.history.v1'
const MAX_ITEMS = 30

function readHistory(): ChatHistoryItem[] {
  try {
    const value = JSON.parse(localStorage.getItem(STORAGE_KEY) || '[]')
    if (!Array.isArray(value)) return []
    return value.filter(
      (item): item is ChatHistoryItem =>
        typeof item?.sessionId === 'string' &&
        typeof item?.title === 'string' &&
        typeof item?.question === 'string' &&
        typeof item?.answer === 'string' &&
        typeof item?.updatedAt === 'number',
    )
  } catch {
    return []
  }
}

function persist() {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(chatHistory.value))
  } catch {
    // History remains available in memory when storage is unavailable.
  }
}

function titleFor(question: string) {
  const compact = question.replace(/\s+/g, ' ').trim()
  return compact.length > 26 ? `${compact.slice(0, 26)}...` : compact || '新对话'
}

export const chatHistory = ref<ChatHistoryItem[]>(readHistory())
export const newChatNonce = ref(0)

export function upsertChatHistory(item: Omit<ChatHistoryItem, 'title' | 'updatedAt'>) {
  const entry: ChatHistoryItem = {
    ...item,
    title: titleFor(item.question),
    updatedAt: Date.now(),
  }
  chatHistory.value = [entry, ...chatHistory.value.filter((current) => current.sessionId !== entry.sessionId)].slice(
    0,
    MAX_ITEMS,
  )
  persist()
}

export function findChatHistory(sessionId: string) {
  return chatHistory.value.find((item) => item.sessionId === sessionId)
}

export function requestNewChat() {
  newChatNonce.value += 1
}
