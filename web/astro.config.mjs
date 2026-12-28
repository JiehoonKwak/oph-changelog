import { defineConfig } from "astro/config";
export default defineConfig({
  site: "https://eyechangelog.floaters.dev",
  devToolbar: { enabled: false },
  build: { inlineStylesheets: "never" },
});
