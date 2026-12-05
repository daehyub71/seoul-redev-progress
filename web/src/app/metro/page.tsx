import TopBar from "@/components/TopBar";

/** 노선도 화면 (자리표시 — 내용은 이후 작업에서 채운다). */
export default function Page() {
  return (
    <>
      <TopBar active="metro"/>
      <main className="p-6">
        <h1 className="text-2xl font-bold">노선도</h1>
      </main>
    </>
  );
}
