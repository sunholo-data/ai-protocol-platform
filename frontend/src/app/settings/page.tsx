// The Google OAuth callback redirects here with ?connected=google or
// ?connect_error=<code>; the Google account section shows a notice for either,
// then the params are dropped so a reload doesn't repeat it.
"use client";

import { Suspense, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import { useAuth } from "@/contexts/AuthContext";
import { SignInRequired } from "@/components/chat/SignInRequired";
import { MemoryList } from "@/components/memory/MemoryList";
import { YourInstructionsCard } from "@/components/projects/YourInstructionsCard";
import { McpTokensSection } from "@/components/settings/McpTokensSection";
import { ModelsSection, useShowModelsSection } from "@/components/settings/ModelsSection";
import { VoiceAndAlerts } from "@/components/settings/VoiceAndAlerts";
import { PageLoading } from "@/components/ui/skeleton";
import { LanguageSection, useShowLanguageSection } from "@/components/settings/LanguageSwitch";
import { useT } from "@/i18n";
import { GoogleDriveConnection, useGoogleOffered } from "@/components/settings/GoogleDriveConnection";

const SECTIONS = [
  { id: "language", label: "navLanguage" },
  { id: "instructions", label: "navInstructions" },
  { id: "memory", label: "navMemory" },
  { id: "voice", label: "navVoice" },
  { id: "models", label: "navModels" },
  { id: "connections", label: "navConnections" },
] as const;

/**
 * Settings: one page for everything personal. The old addresses
 * (/settings/instructions, /memory, /mcp) redirect to their section.
 */
export default function SettingsPage() {
  // useSearchParams needs a Suspense boundary for the static build.
  return (
    <Suspense fallback={<PageLoading />}>
      <Settings />
    </Suspense>
  );
}

function Settings() {
  const { user, loading } = useAuth();
  if (!loading && !user) return <SignInRequired />;
  if (loading || !user) return <PageLoading />;
  // Mounted only once signed in: its requests would go out without a token before that.
  return <SettingsBody />;
}

function SettingsBody() {
  const params = useSearchParams();
  const connected = params.get("connected");
  const connectError = params.get("connect_error");
  useEffect(() => {
    if (connected || connectError) window.history.replaceState(null, "", "/settings");
  }, [connected, connectError]);
  const showModels = useShowModelsSection();
  const showLanguage = useShowLanguageSection();
  const googleOffered = useGoogleOffered();
  // Coming back from Google, always show the section: it carries the outcome.
  const [fromGoogle] = useState(Boolean(connected || connectError));
  const t = useT("SettingsPage");
  const tDrive = useT("GoogleDriveConnection");
  return (
    <div className="mx-auto flex w-full max-w-4xl gap-10 px-4 py-8 md:px-6">
      <nav aria-label={t("navLabel")} className="hidden w-44 shrink-0 md:block">
        <div className="sticky top-6 space-y-0.5">
          {SECTIONS.filter((s) => (s.id !== "models" || showModels) && (s.id !== "language" || showLanguage)).map((s) => (
            <a
              key={s.id}
              href={`#${s.id}`}
              className="block rounded-[var(--radius)] px-3 py-2 text-sm text-muted-foreground hover:bg-muted hover:text-foreground"
            >
              {t(s.label)}
            </a>
          ))}
        </div>
      </nav>
      <main className="min-w-0 flex-1 space-y-10">
        <h1 className="text-2xl font-semibold text-foreground">{t("title")}</h1>

        <LanguageSection />

        <section id="instructions" aria-labelledby="instructions-title" className="scroll-mt-6">
          <h2 id="instructions-title" className="text-lg font-semibold text-foreground">
            {t("instructionsTitle")}
          </h2>
          <p className="mt-1 text-sm text-muted-foreground">{t("instructionsBody")}</p>
          <YourInstructionsCard plain className="mt-3" />
        </section>

        <section id="memory" aria-labelledby="memory-title" className="scroll-mt-6">
          <h2 id="memory-title" className="text-lg font-semibold text-foreground">
            {t("memoryTitle")}
          </h2>
          <p className="mt-1 text-sm text-muted-foreground">{t("memoryBody")}</p>
          <div className="mt-3">
            <MemoryList />
          </div>
        </section>

        <VoiceAndAlerts />

        <ModelsSection />

        <McpTokensSection />

        {(googleOffered || fromGoogle) && (
          <section id="google-drive" aria-labelledby="google-drive-title" className="scroll-mt-6">
            <h2 id="google-drive-title" className="text-lg font-semibold text-foreground">
              {tDrive("sectionTitle")}
            </h2>
            <p className="mt-1 text-sm text-muted-foreground">{tDrive("sectionBody")}</p>
            <div className="mt-3">
              <GoogleDriveConnection connected={connected} connectError={connectError} />
            </div>
          </section>
        )}
      </main>
    </div>
  );
}
