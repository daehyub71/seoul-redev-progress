import TopBar from "@/components/TopBar";

/** 지도 화면 (자리표시 — 내용은 이후 작업에서 채운다). */
export default function Page() {
  return (
    <>
      <TopBar active="map"/>
      <main className="p-6">
        <h1 className="text-2xl font-bold">지도</h1>
      </main>
    </>
  );
}
