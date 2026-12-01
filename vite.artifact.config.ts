import { defineConfig } from "vite";
export default defineConfig({root:"web",base:"./",publicDir:false,build:{outDir:"../dist-artifact",emptyOutDir:true,rolldownOptions:{input:"web/artifact.html"}}});
