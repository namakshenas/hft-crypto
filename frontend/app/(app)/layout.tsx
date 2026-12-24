import { cookies } from "next/headers";
import { AppShell } from "@/components/app-shell";
import { LiveProvider } from "@/components/live-provider";
import { SIDEBAR_COOKIE } from "@/lib/sidebar";

export default async function AppLayout({ children }: { children: React.ReactNode }) {
  // read here, so the first paint already has the sidebar at the width the user left it
  const collapsed = (await cookies()).get(SIDEBAR_COOKIE)?.value === "collapsed";
  return (
    <LiveProvider>
      <AppShell collapsed={collapsed}>{children}</AppShell>
    </LiveProvider>
  );
}
