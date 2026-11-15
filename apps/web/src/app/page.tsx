import { t } from "@/i18n/ru";

export default function HomePage() {
  return (
    <main>
      <h1>{t("app.title")}</h1>
      <p>{t("app.scaffold")}</p>
    </main>
  );
}
