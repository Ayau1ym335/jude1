// FN-UIX-01: the shell header on every screen: product name, start page and about screen.
import Link from "next/link";

import { t } from "../../i18n";

export function AppHeader() {
  return (
    <header>
      <nav aria-label={t("nav.main")}>
        <Link href="/">{t("app.title")}</Link> <Link href="/about">{t("nav.about")}</Link>
      </nav>
    </header>
  );
}
