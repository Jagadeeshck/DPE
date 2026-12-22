import "@testing-library/jest-dom";
import { afterEach, beforeEach } from "vitest";
import { installMatchMedia, setPrefersDark } from "./matchMedia";

beforeEach(() => {
  installMatchMedia();
  setPrefersDark(false);
});

afterEach(() => {
  window.localStorage.clear();
  document.documentElement.removeAttribute("data-theme");
});
