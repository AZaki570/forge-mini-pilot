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
import { HelpCircle } from "lucide-react";
import dynamic from "next/dynamic";
import { useEffect, useReducer, useState } from "react";
import { DatasetProvider, useDataset } from "@/context/DatasetProvider";
import { BackgroundWarmUp } from "@/components/BackgroundWarmUp";
import { GuidedTour } from "@/components/GuidedTour";
import { TOUR_STEPS } from "@/lib/tourSteps";
import { browserStorage, readTourFlag, tourReducer, TOUR_CLOSED, type TourAction } from "@/lib/tourState";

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

function AppFrame() {
  const [tour, dispatch] = useReducer(
    (state: ReturnType<typeof tourReducer>, action: TourAction) => tourReducer(state, action, TOUR_STEPS.length),
    TOUR_CLOSED,
  );
  const [tourReady, setTourReady] = useState(false);

  // Offer the tour once on a new browser. It can always be reopened from the help button.
  useEffect(() => {
    if (readTourFlag(browserStorage()) === null) dispatch({ type: "start" });
    setTourReady(true);
  }, []);

  return (
    <>
      <div
        id="securequery-app-content"
        aria-hidden={tour.open}
        inert={tour.open}
        className="flex h-dvh overflow-hidden bg-white text-[15px] text-[#1c1a22]"
      >
        <a
          href="#main"
          className="sr-only focus:not-sr-only focus:fixed focus:left-3 focus:top-3 focus:z-[60] focus:rounded-lg focus:bg-[#4e2a84] focus:px-4 focus:py-2 focus:text-white"
        >
          Skip to main content
        </a>
        <Sidebar />
        <div className="flex min-w-0 flex-1 flex-col">
          <HeaderBar />
          <MainContent />
        </div>
        <ImportDatasetModal />
        <button
          type="button"
          onClick={() => dispatch({ type: "start" })}
          aria-label="Open guided tour"
          title="Open guided tour"
          className="group fixed bottom-24 right-5 z-40 flex h-12 w-12 items-center justify-center rounded-full bg-[#4e2a84] text-white shadow-[0_4px_14px_rgba(28,26,34,0.22)] transition-colors hover:bg-[#3b1f66] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4e2a84] lg:bottom-6 lg:right-6"
        >
          <HelpCircle className="h-5 w-5" strokeWidth={1.9} aria-hidden />
          <span
            aria-hidden="true"
            className="pointer-events-none absolute right-full mr-3 whitespace-nowrap rounded-md bg-[#1c1a22] px-2.5 py-1.5 text-[12px] font-medium text-white opacity-0 shadow-md transition-opacity group-hover:opacity-100 group-focus-visible:opacity-100"
          >
            Guided tour
          </span>
        </button>
      </div>

      {tourReady && tour.open && (
        <GuidedTour
          state={tour}
          dispatch={dispatch}
          onExit={() => dispatch({ type: "close" })}
        />
      )}
    </>
  );
}

export function SecureQueryApp() {
  return (
    <DatasetProvider>
      <AppFrame />
      <BackgroundWarmUp />
    </DatasetProvider>
  );
}
