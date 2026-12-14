import type { Capacity } from "@/types/operations";
import { Link, useHydrated, useLocation } from "@tanstack/react-router";
import { AnimatePresence, motion } from "framer-motion";
import { useState, type ReactNode } from "react";
import {
  BedDouble,
  Bell,
  Box,
  Building2,
  ChevronLeft,
  ChevronRight,
  Database,
  FlaskConical,
  Gauge,
  Languages,
  LayoutGrid,
  LineChart,
  LogOut,
  Menu,
  MessageSquare,
  Scale,
  Stethoscope,
  Users,
  X,
} from "lucide-react";
import { useApp } from "@/lib/app-state";
import { useHdt } from "@/lib/app-state";
import { cn } from "@/lib/utils";

const NAV = [
  {
    grp: "grp_command",
    items: [
      { to: "/", key: "nav_twin", icon: Box },
      { to: "/overview", key: "nav_overview", icon: LayoutGrid },
      { to: "/alerts", key: "nav_alerts", icon: Bell, badge: true },
    ],
  },
  {
    grp: "grp_hospital",
    items: [
      { to: "/capacity", key: "nav_capacity", icon: BedDouble },
      { to: "/staff", key: "nav_staff", icon: Users },
      { to: "/or", key: "nav_or", icon: Stethoscope },
      { to: "/forecasts", key: "nav_forecast", icon: LineChart },
    ],
  },
  {
    grp: "grp_intelligence",
    items: [
      { to: "/simulator", key: "nav_simulator", icon: FlaskConical },
      { to: "/decisions", key: "nav_decisions", icon: Scale },
      { to: "/assistant", key: "nav_assistant", icon: MessageSquare },
    ],
  },
  { grp: "grp_system", items: [{ to: "/system", key: "nav_system", icon: Database }] },
] as const;

function Brand() {
  const { t } = useApp();
  return (
    <div className="flex items-center gap-3 px-2">
      <div className="bg-brand grid size-10 place-items-center rounded-xl text-primary-foreground shadow-float">
        <Building2 className="size-5" />
      </div>
      <div className="leading-tight">
        <div className="text-sm font-extrabold text-sidebar-accent-foreground">{t("brand")}</div>
        <div className="text-[11px] text-sidebar-foreground/70">{t("brand_sub")}</div>
      </div>
    </div>
  );
}

function NavList({ onNavigate }: { onNavigate?: () => void }) {
  const { t } = useApp();
  const loc = useLocation();
  const alerts = useHdt<{ needs_attention?: number }>("alerts");
  const n = alerts.data?.needs_attention ?? 0;
  return (
    <nav className="space-y-5">
      {NAV.map((g) => (
        <div key={g.grp}>
          <div className="mb-1.5 px-3 text-[10px] font-bold tracking-[0.14em] text-sidebar-foreground/50 uppercase">
            {t(g.grp)}
          </div>
          <ul className="space-y-0.5">
            {g.items.map((it) => {
              const active = it.to === "/" ? loc.pathname === "/" : loc.pathname.startsWith(it.to);
              const Icon = it.icon;
              return (
                <li key={it.to}>
                  <Link
                    to={it.to}
                    onClick={onNavigate}
                    className={cn(
                      "group relative flex items-center gap-3 rounded-lg px-3 py-2 text-[13px] font-medium transition-colors",
                      active
                        ? "bg-sidebar-accent text-sidebar-accent-foreground"
                        : "text-sidebar-foreground hover:bg-sidebar-accent/60 hover:text-sidebar-accent-foreground",
                    )}
                  >
                    {active && (
                      <motion.span
                        layoutId="nav-active"
                        className="absolute inset-y-1.5 start-0 w-[3px] rounded-full bg-sidebar-primary"
                      />
                    )}
                    <Icon className={cn("size-4 shrink-0", active && "text-sidebar-primary")} />
                    <span className="flex-1 truncate">{t(it.key)}</span>
                    {"badge" in it && n > 0 && (
                      <span className="num rounded-full bg-bad px-1.5 text-[10px] font-bold text-destructive-foreground">
                        {n}
                      </span>
                    )}
                  </Link>
                </li>
              );
            })}
          </ul>
        </div>
      ))}
    </nav>
  );
}

function Sidebar() {
  const { t, user, logout, mode } = useApp();
  return (
    <aside className="sticky top-0 hidden h-screen w-64 shrink-0 flex-col gap-6 overflow-y-auto bg-sidebar p-4 lg:flex">
      <Brand />
      <NavList />
      <div className="mt-auto space-y-2 rounded-xl bg-sidebar-accent/50 p-3 text-xs text-sidebar-foreground">
        <div className="flex items-center gap-2">
          <span className={cn("relative grid size-2 place-items-center")}>
            <span
              className={cn(
                "absolute size-2 rounded-full pulse-ring",
                mode === "live" ? "bg-good" : "bg-warn",
              )}
            />
            <span className={cn("size-2 rounded-full", mode === "live" ? "bg-good" : "bg-warn")} />
          </span>
          <b className="text-sidebar-accent-foreground">{t("mode_live")}</b>
        </div>
        {user && mode === "live" && (
          <div className="flex items-center justify-between border-t border-sidebar-border pt-2">
            <span>
              {user.username} · {user.role_label}
            </span>
            <button
              onClick={logout}
              aria-label={t("sign_out")}
              className="rounded p-1 hover:bg-sidebar-accent"
            >
              <LogOut className="size-3.5" />
            </button>
          </div>
        )}
      </div>
    </aside>
  );
}

function MobileNav() {
  const [open, setOpen] = useState(false);
  const { t } = useApp();
  return (
    <>
      <button
        onClick={() => setOpen(true)}
        className="rounded-lg p-2 hover:bg-muted lg:hidden"
        aria-label="menu"
      >
        <Menu className="size-5" />
      </button>
      <AnimatePresence>
        {open && (
          <>
            <motion.div
              className="fixed inset-0 z-50 bg-ink/40 backdrop-blur-sm lg:hidden"
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              onClick={() => setOpen(false)}
            />
            <motion.aside
              className="fixed inset-y-0 start-0 z-50 flex w-72 flex-col gap-6 overflow-y-auto bg-sidebar p-4 lg:hidden"
              initial={{ x: "var(--off)" }}
              animate={{ x: 0 }}
              exit={{ x: "var(--off)" }}
              style={{ ["--off" as string]: "calc(-100% * var(--dirsign, 1))" }}
              transition={{ type: "spring", damping: 30, stiffness: 300 }}
            >
              <div className="flex items-center justify-between">
                <Brand />
                <button
                  onClick={() => setOpen(false)}
                  className="rounded p-1 text-sidebar-foreground"
                  aria-label={t("close")}
                >
                  <X className="size-5" />
                </button>
              </div>
              <NavList onNavigate={() => setOpen(false)} />
            </motion.aside>
          </>
        )}
      </AnimatePresence>
    </>
  );
}

export function Timeline({ compact }: { compact?: boolean }) {
  const { meta, asOf, setAsOf, lang } = useApp();
  const first = meta?.first_day + "T00:00";
  const last = meta?.last_day + "T23:00";
  const value = asOf.slice(0, 16);
  const shift = (hours: number) =>
    new Date(Date.parse(value + ":00Z") + hours * 3600000).toISOString().slice(0, 19);
  if (!meta || !value) return null;
  const Prev = lang === "ar" ? ChevronRight : ChevronLeft;
  const Next = lang === "ar" ? ChevronLeft : ChevronRight;
  return (
    <div className={cn("flex flex-wrap items-center gap-1", compact ? "w-full" : "min-w-0 flex-1")}>
      <button
        disabled={value <= first}
        onClick={() => setAsOf(shift(-1))}
        className="rounded-md p-1.5 hover:bg-muted"
        aria-label={lang === "en" ? "Previous hour" : "الساعة السابقة"}
      >
        <Prev className="size-4" />
      </button>
      <button
        disabled={value >= last}
        onClick={() => setAsOf(shift(1))}
        className="rounded-md p-1.5 hover:bg-muted"
        aria-label={lang === "en" ? "Next hour" : "الساعة التالية"}
      >
        <Next className="size-4" />
      </button>
      <label className="flex flex-col text-xs">
        {lang === "en" ? "Synthetic replay · UTC+02" : "إعادة عرض بيانات اصطناعية · UTC+02"}
        <input
          className="min-w-0 max-w-full rounded border bg-card"
          type="datetime-local"
          step={3600}
          min={first}
          max={last}
          value={value}
          onChange={(e) => {
            if (e.target.value && e.target.validity.valid) setAsOf(e.target.value + ":00");
          }}
        />
      </label>
    </div>
  );
}

function OccupancyAlert() {
  const { lang } = useApp();
  const { data } = useHdt<Capacity>("capacity");
  const warnings = ["ER", "ICU"].flatMap((unit) => {
    const row = data?.units[unit];
    if (!row || !(row.beds_total > 0 && row.occupied_now / row.beds_total > 0.85)) return [];
    const label = lang === "en" ? unit : unit === "ER" ? "الطوارئ" : "العناية المركزة";
    return [label + " " + ((100 * row.occupied_now) / row.beds_total).toFixed(1) + "%"];
  });
  if (!warnings.length) return null;
  return (
    <div role="alert" className="bg-red-700 px-4 py-2 text-center text-sm font-semibold text-white">
      <Link
        to="/capacity"
        className="inline-flex flex-wrap items-center justify-center gap-2 hover:underline"
      >
        <Bell className="size-4" />
        {lang === "ar" ? "الإشغال تجاوز 85٪" : "Occupancy above 85%"} · {warnings.join(" · ")}
      </Link>
    </div>
  );
}

function Welcome({ username }: { username: string }) {
  const { lang, t } = useApp();
  const key = "welcome-v1-" + username;
  const [visible, setVisible] = useState(() => !localStorage.getItem(key));
  const close = () => {
    localStorage.setItem(key, "seen");
    setVisible(false);
  };
  if (!visible) return null;
  return (
    <aside className="border-b bg-primary-soft px-5 py-3 text-sm">
      <div className="flex items-center justify-between gap-2">
        <strong>
          {lang === "ar"
            ? "أهلًا بك في التوأم الرقمي · جولة في ٣ خطوات"
            : "Welcome to the digital twin · 3 quick steps"}
        </strong>
        <button
          className="rounded-lg p-1 hover:bg-card"
          onClick={close}
          aria-label={lang === "ar" ? "إغلاق الجولة" : "Dismiss guide"}
        >
          <X className="size-4" />
        </button>
      </div>
      <div className="mt-2 flex flex-wrap gap-x-6 gap-y-2">
        {(
          [
            ["/overview", "nav_overview", "Check occupancy", "راجع الإشغال"],
            ["/simulator", "nav_simulator", "Compare options", "قارن البدائل"],
            ["/decisions", "nav_decisions", "Review outcomes", "راجع النتائج"],
          ] as const
        ).map(([to, name, en, ar], i) => (
          <Link key={to} to={to} onClick={close} className="hover:underline">
            <b className="text-primary">
              {i + 1} · {t(name)}
            </b>{" "}
            — {lang === "ar" ? ar : en}
          </Link>
        ))}
      </div>
    </aside>
  );
}

function Topbar() {
  const { t, lang, setLang } = useApp();
  return (
    <header className="glass sticky top-0 z-40 flex items-center gap-3 border-x-0 border-t-0 px-4 py-2.5 shadow-none md:px-6">
      <MobileNav />
      <Timeline />
      <button
        onClick={() => setLang(lang === "ar" ? "en" : "ar")}
        className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border bg-card px-2.5 py-1.5 text-xs font-semibold hover:bg-muted"
      >
        <Languages className="size-3.5" /> {t("language")}
      </button>
    </header>
  );
}

function Login() {
  const { t, login, lang, setLang } = useApp();
  const [u, setU] = useState("manager");
  const [p, setP] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  return (
    <div className="bg-hero grid min-h-screen place-items-center p-4">
      <motion.form
        initial={{ opacity: 0, y: 16, scale: 0.98 }}
        animate={{ opacity: 1, y: 0, scale: 1 }}
        transition={{ duration: 0.5, ease: [0.22, 1, 0.36, 1] }}
        onSubmit={async (e) => {
          e.preventDefault();
          setBusy(true);
          setErr("");
          try {
            await login(u, p);
          } catch (x) {
            setErr((x as Error).message);
          } finally {
            setBusy(false);
          }
        }}
        className="surface w-full max-w-sm space-y-4 p-7"
      >
        <div className="flex items-center justify-between">
          <div className="bg-brand grid size-11 place-items-center rounded-xl text-primary-foreground">
            <Gauge className="size-5" />
          </div>
          <button
            type="button"
            onClick={() => setLang(lang === "ar" ? "en" : "ar")}
            className="text-xs font-semibold text-primary"
          >
            {t("language")}
          </button>
        </div>
        <div>
          <h1 className="text-xl font-extrabold">{t("login_title")}</h1>
          <p className="mt-1 text-xs text-muted-foreground">{t("login_hint")}</p>
        </div>
        <label className="block text-sm font-medium">
          {t("username")}
          <input
            value={u}
            onChange={(e) => setU(e.target.value)}
            className="mt-1 w-full rounded-lg border bg-card px-3 py-2"
            autoComplete="username"
          />
        </label>
        <label className="block text-sm font-medium">
          {t("password")}
          <input
            type="password"
            value={p}
            onChange={(e) => setP(e.target.value)}
            className="mt-1 w-full rounded-lg border bg-card px-3 py-2"
            autoComplete="current-password"
          />
        </label>
        {err && (
          <p role="alert" className="text-sm text-bad">
            {err}
          </p>
        )}
        <button
          disabled={busy}
          className="bg-brand w-full rounded-lg py-2.5 text-sm font-bold text-primary-foreground transition-opacity disabled:opacity-60"
        >
          {t("sign_in")}
        </button>
      </motion.form>
    </div>
  );
}

export function AppShell({ children }: { children: ReactNode }) {
  const { needsLogin, lang, user } = useApp();
  const loc = useLocation();
  const hydrated = useHydrated();
  if (!hydrated)
    return (
      <div className="grid min-h-screen place-items-center">
        <span className="size-8 animate-spin rounded-full border-2 border-primary border-t-transparent" />
      </div>
    );
  if (needsLogin) return <Login />;
  return (
    <div className="flex min-h-screen" style={{ ["--dirsign" as string]: lang === "ar" ? -1 : 1 }}>
      <Sidebar />
      <div className="flex min-w-0 flex-1 flex-col">
        <div className="sticky top-0 z-40">
          <Topbar />
          <OccupancyAlert />
        </div>
        {user && <Welcome key={user.username} username={user.username} />}
        <motion.main
          key={loc.pathname}
          initial={{ opacity: 0, y: 8 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.3, ease: [0.22, 1, 0.36, 1] }}
          className="min-w-0 flex-1 p-4 md:p-6 lg:p-8"
        >
          {children}
        </motion.main>
      </div>
    </div>
  );
}
