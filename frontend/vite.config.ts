import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  base: "./", // works behind the Studio's port preview, whatever path it uses
  server: { proxy: { "/api": "http://127.0.0.1:8000" } },
});
