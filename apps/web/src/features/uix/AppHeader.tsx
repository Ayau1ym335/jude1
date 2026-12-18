// FN-UIX-01: the shell header on every screen: product name, the main screens and the about
// screen. Every link is shown to every signed-in user; the server decides who may open what
// (accounts, audit log and configuration answer ROLE_FORBIDDEN to a role without the right), so
// the header never encodes a permission of its own.
import Link from "next/link";

import { t, type MessageKey } from "../../i18n";

export const MAIN_LINKS: readonly { href: string; label: MessageKey }[] = [
  { href: "/cases", label: "nav.cases" },
  { href: "/users", label: "nav.users" },
  { href: "/audit", label: "nav.audit" },
  { href: "/config", label: "nav.config" },
  { href: "/about", label: "nav.about" },
];

export function AppHeader() {
  return (
    <header>
      <nav aria-label={t("nav.main")}>
        <Link href="/">{t("app.title")}</Link>
        {MAIN_LINKS.map((link) => (
          <span key={link.href}>
            {" "}
            <Link href={link.href}>{t(link.label)}</Link>
          </span>
        ))}
      </nav>
    </header>
  );
}
