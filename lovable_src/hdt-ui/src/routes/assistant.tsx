import { useQueryClient } from "@tanstack/react-query";
import { createFileRoute } from "@tanstack/react-router";
import { useEffect, useRef, useState } from "react";
import { Bot, Send, Trash2, UserRound } from "lucide-react";
import { toast } from "sonner";
import { api } from "@/lib/api";
import { useApp, useHdt } from "@/lib/app-state";
import { cn } from "@/lib/utils";
import { Empty, PageHead, Panel } from "@/components/hdt/kit";

export const Route = createFileRoute("/assistant")({
  head: () => ({
    meta: [
      { title: "Assistant · Hospital Digital Twin" },
      {
        name: "description",
        content:
          "Ask questions about hospital operations, answered from the data pack with evidence.",
      },
      { property: "og:title", content: "Hospital operations assistant" },
      {
        property: "og:description",
        content: "Evidence-backed answers about beds, staff, ER and OR.",
      },
    ],
  }),
  component: Assistant,
});

type Msg = {
  role: string;
  content?: string;
  text: string;
  evidence?: { id: string; label: string; table?: string; period?: string | null }[];
  suggestions?: string[];
  notes?: string[];

  fallback?: string;
  mode?: string;
};

function Assistant() {
  const { t, asOf, lang, mode, can } = useApp();
  const prompts = [
    ...(can("preview")
      ? [
          [
            "ER bed demand +30%",
            "طلب أسرّة الطوارئ +30٪",
            "What if demand for ER beds increases by 30%?",
            "لو زاد طلب الطوارئ على الأسرّة 30٪؟",
          ],
          [
            "Ward demand +50%",
            "طلب الداخلي +50٪",
            "What if demand for WARD increases by 50%?",
            "لو زاد طلب القسم الداخلي 50٪؟",
          ],
        ]
      : []),
    [
      "OR delays",
      "تأخير العمليات",
      "How often are operating room procedures delayed?",
      "ما نسبة تأخير العمليات؟",
    ],
    [
      "ICU occupancy",
      "إشغال العناية",
      "What is the ICU occupancy now?",
      "ما هو إشغال العناية المركزة الآن؟",
    ],
  ];
  const client = useQueryClient();
  const hist = useHdt<{ history: Msg[] }>("assistant", { scoped: false });
  const [chat, setChat] = useState<Msg[]>([]);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const edited = useRef(false);
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!edited.current && hist.data?.history) {
      const h = Array.isArray(hist.data.history) ? hist.data.history : [];
      setChat(
        h.map((m) => ({
          ...m,
          role: String(m?.role ?? "assistant"),
          text: str(m?.text ?? m?.content),
        })),
      );
    }
  }, [hist.data]);
  // Braces matter: newer Chrome returns a Promise from scrollIntoView, and React
  // would treat a returned value as the effect cleanup ("destroy is not a function").
  useEffect(() => {
    end.current?.scrollIntoView({ behavior: "smooth" });
  }, [chat]);
  const ask = async (q: string) => {
    if (!q.trim() || busy) return;
    edited.current = true;
    setChat((c) => [...c, { role: "user", text: q }]);
    setText("");
    setBusy(true);
    try {
      const r = await api<Msg & { answer: string }>("/api/assistant", {
        message: q,
        as_of: asOf,
        language: lang,
        decision_id: sessionStorage.getItem("selectedDecision"),
        simulation_id: sessionStorage.getItem("selectedSimulation"),
      });
      await client.cancelQueries({ queryKey: ["hdt", mode, "/api/assistant"] });
      void client.invalidateQueries({
        predicate: (q) =>
          q.queryKey[0] === "hdt" &&
          q.queryKey[1] === mode &&
          ["/api/status", "/api/assistant"].includes(String(q.queryKey[2]).split("?")[0]),
        refetchType: "none",
      });
      setChat((c) => [
        ...c,
        {
          role: "assistant",
          text: str(r?.answer),
          evidence: Array.isArray(r?.evidence) ? r.evidence : [],
          suggestions: Array.isArray(r?.suggestions) ? r.suggestions.map(str) : [],
          notes: Array.isArray(r?.notes) ? r.notes.map(str) : [],

          fallback: r?.fallback,
          mode: r?.mode,
        },
      ]);
    } catch (e) {
      toast.error(str(e instanceof Error ? e.message : e));
      setChat((c) => c.slice(0, -1));
      setText((draft) => draft || q);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="mx-auto max-w-4xl">
      <PageHead title={t("nav_assistant")} sub={t("assistant_sub")} />
      <Panel
        prov="agent"
        title={t("conversation")}
        right={
          <button
            disabled={busy || !chat.length}
            onClick={async () => {
              setBusy(true);
              try {
                await api("/api/assistant/reset", {});
                await client.cancelQueries({ queryKey: ["hdt", mode, "/api/assistant"] });
                client.setQueryData(["hdt", mode, "/api/assistant"], { history: [] });
                edited.current = true;
                setChat([]);
              } catch (e) {
                toast.error(e instanceof Error ? e.message : String(e));
              } finally {
                setBusy(false);
              }
            }}
            className="inline-flex items-center gap-1.5 rounded-lg px-2 py-1 text-xs hover:bg-muted"
          >
            <Trash2 className="size-3.5" /> {t("clear_chat")}
          </button>
        }
      >
        <div className="flex h-[55vh] flex-col">
          <div className="flex-1 space-y-3 overflow-y-auto pe-1">
            {chat.map((m, i) => (
              <div
                key={i}
                className={cn(
                  "flex gap-2.5 animate-in fade-in slide-in-from-bottom-2 duration-300",
                  m.role === "user" && "flex-row-reverse",
                )}
              >
                <span
                  className={cn(
                    "grid size-8 shrink-0 place-items-center rounded-full",
                    m.role === "user" ? "bg-muted" : "bg-brand text-primary-foreground",
                  )}
                >
                  {m.role === "user" ? (
                    <UserRound className="size-4" />
                  ) : (
                    <Bot className="size-4" />
                  )}
                </span>
                <div
                  className={cn(
                    "max-w-[80%] rounded-2xl px-4 py-2.5 text-sm leading-relaxed whitespace-pre-wrap",
                    m.role === "user" ? "bg-primary text-primary-foreground" : "bg-muted",
                  )}
                >
                  <span dir="auto">{m.text}</span>
                  {m.evidence?.length ? (
                    <details className="mt-2 text-xs text-muted-foreground">
                      <summary>{lang === "en" ? "View details" : "عرض التفاصيل"}</summary>
                      {m.evidence.map((e, j: number) => (
                        <div key={j} dir="auto">
                          <b className="num text-foreground">[{str(e?.id)}]</b> {str(e?.label)}{" "}
                          {e.table && (
                            <span>
                              · {e.table} {e.period}
                            </span>
                          )}
                        </div>
                      ))}
                    </details>
                  ) : null}
                  {m.mode === "llm" && (
                    <div className="mt-1 text-xs text-muted-foreground">
                      {lang === "ar" ? "صياغة Groq من بيانات المستشفى" : "Groq · hospital evidence"}
                    </div>
                  )}
                  {m.mode === "llm_fallback" && (
                    <div className="mt-1 text-xs text-muted-foreground">
                      {lang === "ar"
                        ? "الإجابة من بيانات المستشفى المحلية."
                        : "Answered from local hospital data."}
                    </div>
                  )}
                  {m.suggestions?.length ? (
                    <div className="mt-2 flex flex-wrap gap-1.5">
                      {m.suggestions.map((s, j) => (
                        <button
                          key={j}
                          onClick={() => ask(s)}
                          className="rounded-full border bg-card px-2.5 py-0.5 text-xs text-foreground hover:bg-primary-soft"
                        >
                          {s}
                        </button>
                      ))}
                    </div>
                  ) : null}
                </div>
              </div>
            ))}
            {busy && (
              <div className="flex gap-1 ps-11">
                {[0, 1, 2].map((i) => (
                  <span
                    key={i}
                    className="size-2 animate-bounce rounded-full bg-primary/50"
                    style={{ animationDelay: `${i * 0.15}s` }}
                  />
                ))}
              </div>
            )}
            <div ref={end} />
          </div>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              ask(text);
            }}
            className="mt-3 flex gap-2"
          >
            <input
              value={text}
              onChange={(e) => setText(e.target.value)}
              placeholder={t("ask_ph")}
              className="min-w-0 flex-1 rounded-xl border bg-card px-4 py-2.5 text-sm"
              disabled={!mode}
            />
            <button
              disabled={busy || !mode}
              className="bg-brand grid size-11 place-items-center rounded-xl text-primary-foreground disabled:opacity-50"
              aria-label={t("send")}
            >
              <Send className="size-4 rtl:-scale-x-100" />
            </button>
          </form>
          <div className="mt-2 flex flex-wrap gap-2">
            {prompts.map(([en, ar, qEn, qAr]) => (
              <button
                key={en}
                disabled={busy || !mode}
                onClick={() => ask(lang === "ar" ? qAr : qEn)}
                className="rounded-full border bg-primary-soft px-3 py-1.5 text-xs font-semibold text-primary hover:border-primary disabled:opacity-50"
              >
                {lang === "ar" ? ar : en}
              </button>
            ))}
          </div>
        </div>
      </Panel>
    </div>
  );
}

function str(v: unknown): string {
  if (v == null) return "";
  if (typeof v === "string") return v;
  if (typeof v === "number" || typeof v === "boolean") return String(v);
  try {
    return JSON.stringify(v);
  } catch {
    return "";
  }
}
