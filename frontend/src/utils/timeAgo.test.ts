import { describe, expect, it } from 'vitest'
import { timeAgo } from './timeAgo'

const NOW = Date.parse('2026-10-07T12:00:00Z')

describe('timeAgo', () => {
  it('says never when there is no time', () => {
    expect(timeAgo(null, NOW)).toBe('never')
  })

  it('rounds down to the largest whole unit', () => {
    expect(timeAgo('2026-10-07T11:59:30Z', NOW)).toBe('just now')
    expect(timeAgo('2026-10-07T11:55:00Z', NOW)).toBe('5 min ago')
    expect(timeAgo('2026-10-07T09:00:00Z', NOW)).toBe('3 h ago')
    expect(timeAgo('2026-10-05T12:00:00Z', NOW)).toBe('2 days ago')
  })
})
