import type { ReactNode } from "react";

import { CsrfSource } from "../features/iam/CsrfSource";
import { AppHeader } from "../features/uix/AppHeader";
import { t } from "../i18n";
import { mono, sans } from "./fonts";
import "./globals.css";

export const metadata = {
  title: t("app.title"),
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="ru" className={`${sans.variable} ${mono.variable}`}>
      <body>
        <CsrfSource />
        <AppHeader />
        {children}
      </body>
    </html>
  );
}
