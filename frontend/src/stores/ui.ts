import { create } from 'zustand'

// Drafts never leave memory. Conversation IDs are scoped to a signed-in workspace.
type UI = {
  drafts: Record<string, string>
  setDraft: (key: string, value: string) => void
  reset: () => void
}
export const useUI = create<UI>((set) => ({
  drafts: {},
  setDraft: (key, value) =>
    set((state) => {
      const drafts = { ...state.drafts }
      if (value) drafts[key] = value
      else delete drafts[key]
      return { drafts }
    }),
  reset: () => set({ drafts: {} }),
}))
