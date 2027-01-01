import { describe, it, expect } from 'vitest'
import { terminal, ws } from './client'
describe('API helpers', () => {
  it('recognizes all terminal states', () => {
    for (const status of ['SUCCEEDED', 'FAILED', 'REJECTED', 'NEEDS_CLARIFICATION', 'CANCELLED'])
      expect(terminal(status)).toBe(true)
    for (const status of ['QUEUED', 'RUNNING', 'CANCEL_REQUESTED']) expect(terminal(status)).toBe(false)
  })
  it('escapes workspace identifiers', () => expect(ws('a/b')).toBe('/workspaces/a%2Fb'))
})
