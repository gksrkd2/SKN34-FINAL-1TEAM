// /guide/[slug] — 백과 글. 없는 글은 404예요.
// 글 속 용어 · 관련 용어를 누르면 글 위에 자세히 칸이 열려요(?term=).
import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { AppHeader } from "@/components/site/AppHeader";
import { Main } from "@/components/site/Frame";
import { ArticleView } from "@/components/guide/ArticleView";
import { OpenTerm } from "@/components/guide/TermDetail";
import { articleBySlug, plain } from "@/lib/guide";

type Props = { params: Promise<{ slug: string }>; searchParams: Promise<{ term?: string | string[] }> };

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const a = articleBySlug((await params).slug);
  return a ? { title: a.title, description: plain(a.lead) } : { title: "믿집 백과" };
}

export default async function GuideArticlePage({ params, searchParams }: Props) {
  const a = articleBySlug((await params).slug);
  if (!a) notFound();
  const { term } = await searchParams;
  return (
    <>
      <AppHeader phone={{ title: "믿집 백과", back: "/guide" }} />
      <Main>
        <ArticleView a={a} />
        <OpenTerm id={term} />
      </Main>
    </>
  );
}
