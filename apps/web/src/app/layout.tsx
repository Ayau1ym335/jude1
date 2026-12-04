import type { ReactNode } from "react";

import { AppHeader } from "../features/uix/AppHeader";
import { t } from "../i18n";

export const metadata = {
  title: t("app.title"),
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="ru">
      <body>
        <AppHeader />
        {children}
      </body>
    </html>
  );
}
