// 머리 · 아래 탭 바가 같이 쓰는 '누가 · 안 읽은 알림 수'. 한 요청 안에서는 한 번만 읽어요(React cache).
import { cache } from "react";
import { getUnread } from "@/lib/api/notify";
import { listThreadsOnce } from "@/lib/api/thread";
import { getSession } from "@/lib/session";

export const getShellData = cache(async () => {
  const session = await getSession();
  const unread = session && session.role !== "admin" ? await getUnread() : 0;
  // 채팅 메뉴 배지: 안 읽은 글이 있는 대화 수(고객 · 업체만)
  const chatUnread = session && (session.role === "customer" || session.role === "vendor")
    ? (await listThreadsOnce().catch(() => [])).filter((t) => t.unread > 0).length
    : 0;
  return { session, unread, chatUnread };
});
