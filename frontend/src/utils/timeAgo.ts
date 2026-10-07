/** "just now", "5 min ago", "3 h ago", "2 days ago", or "never" when there is no time. */
export function timeAgo(isoTime: string | null, now: number = Date.now()): string {
  if (!isoTime) return 'never'
  const seconds = Math.floor((now - new Date(isoTime).getTime()) / 1000)
  if (seconds < 60) return 'just now'
  if (seconds < 3600) return `${Math.floor(seconds / 60)} min ago`
  if (seconds < 86400) return `${Math.floor(seconds / 3600)} h ago`
  return `${Math.floor(seconds / 86400)} days ago`
}
