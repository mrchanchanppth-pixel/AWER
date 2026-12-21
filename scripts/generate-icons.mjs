import { readFile, mkdir, writeFile } from "node:fs/promises";
import { Resvg } from "@resvg/resvg-js";
import pngToIco from "png-to-ico";

const svg = await readFile(new URL("../assets/logo.svg", import.meta.url));
const directory = new URL("../src-tauri/icons/", import.meta.url);
await mkdir(directory, { recursive: true });
const sizes = [16, 32, 48, 64, 128, 256];
const images = sizes.map((size) => Buffer.from(new Resvg(svg, {
  fitTo: { mode: "width", value: size },
}).render().asPng()));
await writeFile(new URL("icon.ico", directory), await pngToIco(images));
await writeFile(new URL("icon.png", directory), images.at(-1));
await writeFile(new URL("wizard-small.png", directory), images.at(-1));
const logo = svg.toString().replace(/^[\s\S]*?<svg[^>]*>/, "").replace(/<\/svg>\s*$/, "");
const wizard = '<svg xmlns="http://www.w3.org/2000/svg" width="656" height="1256" viewBox="0 0 164 314">' +
  '<rect width="164" height="314" fill="#111214"/>' +
  '<g fill="none" stroke="#2a2b32" stroke-width="1">' +
  Array.from({ length: 13 }, (_, i) => '<path d="M0 ' + (205 + i * 9) + ' Q42 ' + (180 + i * 9) + ' 82 ' + (205 + i * 9) + ' T164 ' + (205 + i * 9) + '"/>').join("") +
  '</g><g transform="translate(28 83) scale(.84)">' + logo + '</g>' +
  '<path d="M28 199h108" stroke="#dc2626" stroke-width="2"/></svg>';
await writeFile(new URL("wizard.png", directory), new Resvg(wizard).render().asPng());
