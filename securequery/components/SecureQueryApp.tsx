"use client";

import { HeaderBar } from "@/components/HeaderBar";
import { ImportDatasetModal } from "@/components/ImportDatasetModal";
import { Sidebar } from "@/components/Sidebar";
import { AnalysisWorkspaceView } from "@/components/views/AnalysisWorkspaceView";
import { DatasetsView } from "@/components/views/DatasetsView";
import { DatasetInsightsView } from "@/components/views/DatasetInsightsView";
import { PatientLookupView } from "@/components/views/PatientLookupView";
import { FaqView } from "@/components/views/FaqView";
import { VariableDictionaryView } from "@/components/views/VariableDictionaryView";
import dynamic from "next/dynamic";
import { DatasetProvider, useDataset } from "@/context/DatasetProvider";

// CodeMirror is only needed on this page, so keep it out of the main bundle.
const SandboxView = dynamic(() => import("@/components/views/SandboxView").then((m) => m.SandboxView), {
  ssr: false,
  loading: () => <div className="p-6 text-[14px] text-[#6b6875]">Loading sandbox…</div>,
});

const VIEW_TITLES = {
  workspace: "Analysis Workspace",
  datasets: "Datasets",
  insights: "Dataset Insights",
  dictionary: "Variable Dictionary",
  sandbox: "SQL Sandbox",
  patient: "Patient Lookup",
  faq: "FAQ",
} as const;

function MainContent() {
  const { nav } = useDataset();

  return (
    <main id="main" tabIndex={-1} className="min-h-0 flex-1 outline-none">
      <h1 className="sr-only">{VIEW_TITLES[nav]}</h1>
      {nav === "workspace" && <AnalysisWorkspaceView />}
      {nav === "datasets" && <DatasetsView />}
      {nav === "insights" && <DatasetInsightsView />}
      {nav === "dictionary" && <VariableDictionaryView />}
      {nav === "sandbox" && <SandboxView />}
      {nav === "patient" && <PatientLookupView />}
      {nav === "faq" && <FaqView />}
    </main>
  );
}

export function SecureQueryApp() {
  return (
    <DatasetProvider>
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:fixed focus:left-3 focus:top-3 focus:z-[60] focus:rounded-lg focus:bg-[#4e2a84] focus:px-4 focus:py-2 focus:text-white"
      >
        Skip to main content
      </a>
      <div className="flex h-dvh overflow-hidden bg-white text-[15px] text-[#1c1a22]">
        <Sidebar />
        <div className="flex min-w-0 flex-1 flex-col">
          <HeaderBar />
          <MainContent />
        </div>
      </div>
      <ImportDatasetModal />
    </DatasetProvider>
  );
}
