// Self-hosted typefaces (no request to a font CDN): Inter for text, Roboto Mono for codes, hashes,
// identifiers and measured values. Variable fonts, subset to Latin and Cyrillic and converted to
// WOFF2 from the files in docs/ (inter.zip, Roboto_Mono.zip). Both are under the SIL Open Font
// License 1.1 (fonts/OFL-*.txt) with no reserved font name, so the subset may keep its name.
import localFont from "next/font/local";

export const sans = localFont({
  src: "./fonts/Inter-Variable.woff2",
  variable: "--font-sans",
  weight: "100 900",
  display: "swap",
});

export const mono = localFont({
  src: "./fonts/RobotoMono-Variable.woff2",
  variable: "--font-mono",
  weight: "100 700",
  display: "swap",
});
