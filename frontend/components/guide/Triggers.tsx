"use client";
// 백과 화면의 '찾기 칸'. 누르면 백과 레이아웃에 하나 있는 찾기 창(GuideFind)을 열어요. openAsk는 다른 화면이 AI 창을 열 때 써요.
import { ASK_EVENT, FIND_EVENT } from "@/lib/guide/shared";
import { Icon } from "@/components/ui/Icon";
import s from "./guide.module.css";

export const openFind = () => window.dispatchEvent(new Event(FIND_EVENT));
export const openAsk = (text = "") => window.dispatchEvent(new CustomEvent(ASK_EVENT, { detail: { text } }));

export function FindButton({ label = "용어나 궁금한 것을 찾아보세요" }: { label?: string }) {
  return (
    <button type="button" className={s.searchBtn} onClick={openFind} aria-haspopup="dialog">
      <Icon name="search" size={20} />
      <span>{label}</span>
      <kbd aria-hidden="true">Ctrl K</kbd>
    </button>
  );
}
