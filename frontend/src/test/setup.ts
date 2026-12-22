import "@testing-library/jest-dom";
import { configure } from "@testing-library/react";
import { afterEach, beforeEach } from "vitest";
import { installMatchMedia, setPrefersDark } from "./matchMedia";

configure({ asyncUtilTimeout: 5000 });
beforeEach(() => {
  installMatchMedia();
  setPrefersDark(false);
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.removeAttribute("data-theme");
});
