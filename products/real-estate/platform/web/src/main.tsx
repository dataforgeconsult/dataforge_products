import "@fontsource/schibsted-grotesk/400.css";
import "@fontsource/schibsted-grotesk/500.css";
import "@fontsource/schibsted-grotesk/600.css";
import "@fontsource/schibsted-grotesk/700.css";
import "@fontsource/schibsted-grotesk/800.css";
import "./styles.css";
import React from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { Shell } from "./components/Shell";
import { ToastHost } from "./components/ui";
import { SessionProvider } from "./lib/session";
import { FieldApp } from "./pages/Field";
import { AcceptInvite, Contact, Forgot, Landing, Legal, Login, Pricing, ResetPassword, Signup, VerifyEmail } from "./pages/Public";
import { AvmPage, EntityPage, IndexPage, MaintenancePage, PrivacyPage, RegistryPage, RentRiskPage, SyncPage, VacancyPage } from "./pages/Solutions";
import { Admin, ApiKeys, Audit, Billing, GetStarted, OrgSettings, Overview, Security, Team } from "./pages/Workspace";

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
            <Route path="/field" element={<FieldApp />} />
            <Route path="/app" element={<Shell />}>
              <Route index element={<Overview />} />
              <Route path="get-started" element={<GetStarted />} />
              <Route path="entity" element={<EntityPage />} />
              <Route path="valuation" element={<AvmPage />} />
              <Route path="price-index" element={<IndexPage />} />
              <Route path="registry" element={<RegistryPage />} />
              <Route path="rent-risk" element={<RentRiskPage />} />
              <Route path="vacancy" element={<VacancyPage />} />
              <Route path="maintenance" element={<MaintenancePage />} />
              <Route path="privacy" element={<PrivacyPage />} />
              <Route path="field-sync" element={<SyncPage />} />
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
