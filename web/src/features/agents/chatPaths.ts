/** 会话深链接带精确公开编号，不依赖上次保存在浏览器中的选择。 */
export function chatThreadPath(profileId: string, threadId: string): string {
  return `/agents/${encodeURIComponent(profileId)}?view=conversation&thread=${encodeURIComponent(threadId)}`;
}
