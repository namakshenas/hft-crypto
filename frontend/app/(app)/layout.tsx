import { AppHeader } from "@/components/app-header";
import { LiveProvider } from "@/components/live-provider";

export default function AppLayout({ children }: { children: React.ReactNode }) {
  return (
    <LiveProvider>
      <AppHeader />
      <main className="mx-auto flex max-w-[1600px] flex-col gap-4 px-4 py-4">{children}</main>
    </LiveProvider>
  );
}
