import "@fontsource/public-sans/400.css";
import "@fontsource/public-sans/500.css";
import "@fontsource/public-sans/600.css";
import "@fontsource/public-sans/700.css";
import "@fontsource/public-sans/800.css";
import "./styles.css";
import React from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { Shell } from "./components/Shell";
import { ToastHost } from "./components/ui";
import { SessionProvider } from "./lib/session";
import { DefensePage, EducationPage, ExecutivePage, GovernancePage, GrievancesPage, HealthPage, InfrastructurePage, JudicialPage, LegislativePage, OpenDataPage, Overview,
  ScorecardPage, Structure, WhistlePage } from "./pages/Console";
import { PortalComplaints, PortalCourts, PortalData, PortalGovernance, PortalHome, PortalLaws, PortalLayout, PortalRate, PortalReport, PortalSector, PortalSpending } from "./pages/Portal";
import { AcceptInvite, Contact, Forgot, Landing, Legal, Login, Pricing, ResetPassword, Signup, VerifyEmail } from "./pages/Public";
import { Admin, ApiKeys, Audit, Billing, GetStarted, OrgSettings, Security, Team } from "./pages/Workspace";

createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <BrowserRouter>
      <ToastHost>
        <SessionProvider>
          <Routes>
            <Route path="/" element={<Landing />} />
            <Route path="/pricing" element={<Pricing />} />
            <Route path="/signup" element={<Signup />} />
            <Route path="/login" element={<Login />} />
            <Route path="/forgot-password" element={<Forgot />} />
            <Route path="/reset-password" element={<ResetPassword />} />
            <Route path="/verify-email" element={<VerifyEmail />} />
            <Route path="/invite" element={<AcceptInvite />} />
            <Route path="/contact" element={<Contact />} />
            <Route path="/legal/privacy" element={<Legal kind="privacy" />} />
            <Route path="/legal/terms" element={<Legal kind="terms" />} />
            <Route path="/p/:slug" element={<PortalLayout />}>
              <Route index element={<PortalHome />} />
              <Route path="spending" element={<PortalSpending />} />
              <Route path="laws" element={<PortalLaws />} />
              <Route path="courts" element={<PortalCourts />} />
              <Route path="sector/:name" element={<PortalSector />} />
              <Route path="complaints" element={<PortalComplaints />} />
              <Route path="report" element={<PortalReport />} />
              <Route path="rate" element={<PortalRate />} />
              <Route path="data" element={<PortalData />} />
              <Route path="governance" element={<PortalGovernance />} />
            </Route>
            <Route path="/app" element={<Shell />}>
              <Route index element={<Overview />} />
              <Route path="get-started" element={<GetStarted />} />
              <Route path="structure" element={<Structure />} />
              <Route path="executive" element={<ExecutivePage />} />
              <Route path="legislative" element={<LegislativePage />} />
              <Route path="judicial" element={<JudicialPage />} />
              <Route path="health" element={<HealthPage />} />
              <Route path="education" element={<EducationPage />} />
              <Route path="infrastructure" element={<InfrastructurePage />} />
              <Route path="defence" element={<DefensePage />} />
              <Route path="grievances" element={<GrievancesPage />} />
              <Route path="whistleblower" element={<WhistlePage />} />
              <Route path="scorecard" element={<ScorecardPage />} />
              <Route path="open-data" element={<OpenDataPage />} />
              <Route path="governance" element={<GovernancePage />} />
              <Route path="settings/team" element={<Team />} />
              <Route path="settings/api-keys" element={<ApiKeys />} />
              <Route path="settings/billing" element={<Billing />} />
              <Route path="settings/organisation" element={<OrgSettings />} />
              <Route path="settings/security" element={<Security />} />
              <Route path="settings/audit" element={<Audit />} />
              <Route path="admin" element={<Admin />} />
            </Route>
            <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
        </SessionProvider>
      </ToastHost>
    </BrowserRouter>
  </React.StrictMode>
);
