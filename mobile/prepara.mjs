// Copia l'app web in www/ e aggiunge il ponte verso le funzioni native del telefono.
import { cpSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { build } from "esbuild";

rmSync("www", { recursive: true, force: true });
cpSync("../app", "www", { recursive: true });
rmSync("www/sw.js"); // i file sono già dentro l'app
for (const f of ["avvisi.html", "avvisi.js", "avvisi.webmanifest"]) rmSync(`www/${f}`); // solo per i responsabili, via web
await build({ entryPoints: ["nativo.js"], bundle: true, minify: true, outfile: "www/nativo.js", target: ["chrome100", "safari16"] });
const html = readFileSync("www/index.html", "utf8");
const nuovo = html.replace('<script src="config.js"></script>', '<script src="nativo.js"></script>\n<script src="config.js"></script>');
if (nuovo === html) throw new Error("index.html è cambiato: non trovo dove inserire nativo.js");
writeFileSync("www/index.html", nuovo);
