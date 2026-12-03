import { readFile, writeFile, readdir } from "node:fs/promises";
await writeFile(
  new URL("../../web/index.html", import.meta.url),
  await readFile(new URL("../../web/app/index.html", import.meta.url)),
);
const dependencies = ["react", "react-dom", "@base-ui/react", "lucide-react"];
let notices = "Campus Spaces frontend — third-party license notices\n\n";
const visited = new Set();
async function include(dependency) {
  if (visited.has(dependency)) return;
  visited.add(dependency);
  const directory = new URL(
    "../node_modules/" + dependency + "/",
    import.meta.url,
  );
  const metadata = JSON.parse(
    await readFile(new URL("package.json", directory), "utf8"),
  );
  const license = (await readdir(directory)).find((file) =>
    /^licen[sc]e(?:\.(?:md|txt))?$/i.test(file),
  );
  if (!license) throw new Error("Missing license for " + dependency);
  notices +=
    dependency +
    "\n" +
    (await readFile(new URL(license, directory), "utf8")) +
    "\n\n";
  for (const child of Object.keys(metadata.dependencies || {}).sort())
    await include(child);
}
for (const dependency of dependencies) await include(dependency);
await writeFile(
  new URL("../../web/app/THIRD_PARTY_NOTICES.txt", import.meta.url),
  notices.trimEnd() + "\n",
);
