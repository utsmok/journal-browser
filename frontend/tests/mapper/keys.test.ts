import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { clearMapperKeys, keysRemembered, loadMapperKeys, saveMapperKeys } from "@/lib/mapper/keys";

describe("mapper keys storage", () => {
  beforeEach(() => {
    window.sessionStorage.clear();
    window.localStorage.clear();
  });

  afterEach(() => {
    window.sessionStorage.clear();
    window.localStorage.clear();
  });

  it("saves to sessionStorage by default", () => {
    saveMapperKeys({ openalex: "k1" }, false);
    expect(window.sessionStorage.getItem("jb-mapper-keys")).toBe(
      JSON.stringify({ openalex: "k1" }),
    );
    expect(window.localStorage.getItem("jb-mapper-keys-local")).toBeNull();
    expect(loadMapperKeys()).toEqual({ openalex: "k1" });
    expect(keysRemembered()).toBe(false);
  });

  it("saves to localStorage with remember, dropping the session copy", () => {
    saveMapperKeys({ openalex: "k1" }, false);
    saveMapperKeys({ openalex: "k1" }, true);
    expect(window.localStorage.getItem("jb-mapper-keys-local")).toBe(
      JSON.stringify({ openalex: "k1" }),
    );
    expect(window.sessionStorage.getItem("jb-mapper-keys")).toBeNull();
    expect(keysRemembered()).toBe(true);
  });

  it("loads keys kept on the device even in a new session", () => {
    saveMapperKeys({ core: "c1" }, true);
    // A new tab shares localStorage but starts with an empty sessionStorage.
    expect(loadMapperKeys()).toEqual({ core: "c1" });
  });

  it("drops empty and whitespace-only keys", () => {
    saveMapperKeys({ openalex: "  ", pubmed: "p1", core: "" }, false);
    expect(loadMapperKeys()).toEqual({ pubmed: "p1" });
  });

  it("clear removes both stores", () => {
    saveMapperKeys({ openalex: "k1" }, false);
    clearMapperKeys();
    expect(loadMapperKeys()).toEqual({});
  });

  it("notifies listeners when keys change", () => {
    let changes = 0;
    window.addEventListener("jb-mapper-keys-changed", () => changes++);
    saveMapperKeys({ openalex: "k1" }, false);
    expect(changes).toBe(1);
  });
});
