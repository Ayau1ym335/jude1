// FN-UIX-01: the shell header on every screen: product name, the main screens and the about
// screen. Every link is shown to every signed-in user; the server decides who may open what
// (accounts, audit log and configuration answer ROLE_FORBIDDEN to a role without the right), so
// the header never encodes a permission of its own. The screen in view is marked as the current
// page (aria-current), which the theme shows in the accent colour.
"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

import { t, type MessageKey } from "../../i18n";
import { Logo } from "./Logo";

export const MAIN_LINKS: readonly { href: string; label: MessageKey }[] = [
  { href: "/cases", label: "nav.cases" },
  { href: "/users", label: "nav.users" },
  { href: "/audit", label: "nav.audit" },
  { href: "/config", label: "nav.config" },
  { href: "/about", label: "nav.about" },
];

function isCurrent(path: string | null, href: string): boolean {
  return path !== null && (path === href || path.startsWith(`${href}/`));
}

export function AppHeader() {
  const path = usePathname();
  return (
    <header>
      <nav aria-label={t("nav.main")}>
        <Link href="/" data-home="" aria-current={path === "/" ? "page" : undefined}>
          <Logo />
          {t("app.title")}
        </Link>
        {MAIN_LINKS.map((link) => (
          <Link
            key={link.href}
            href={link.href}
            aria-current={isCurrent(path, link.href) ? "page" : undefined}
          >
            {t(link.label)}
          </Link>
        ))}
      </nav>
    </header>
  );
}
