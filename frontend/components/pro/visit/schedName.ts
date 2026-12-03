"use client";
// 실측 일정 이름(업체가 알아보기 쉬운 이름). 이 브라우저에만 저장해요(localStorage). 바뀌면 같은 화면의 칸 · 창 · 채팅 옆 칸이 같이 바뀌어요.
import { useEffect, useState } from "react";

const KEY = (id: string) => `mj:sched-name:${id}`;
const EVENT = "mj-sched-name";

function readName(id: string): string | null {
  try {
    return localStorage.getItem(KEY(id));
  } catch {
    return null;
  }
}

export function writeName(id: string, name: string | null) {
  try {
    if (name) localStorage.setItem(KEY(id), name);
    else localStorage.removeItem(KEY(id));
  } catch {
    /* 저장이 막힌 브라우저: 이번 화면에서만 바뀌어요 */
  }
  window.dispatchEvent(new CustomEvent(EVENT, { detail: { id, name } }));
}

/** 이 요청에 붙인 이름(없으면 null) */
export function useSchedName(visitId: string): string | null {
  const [name, setName] = useState<string | null>(null);
  useEffect(() => {
    setName(readName(visitId));
    const on = (e: Event) => {
      const d = (e as CustomEvent<{ id: string; name: string | null }>).detail;
      if (d.id === visitId) setName(d.name);
    };
    window.addEventListener(EVENT, on);
    return () => window.removeEventListener(EVENT, on);
  }, [visitId]);
  return name;
}
