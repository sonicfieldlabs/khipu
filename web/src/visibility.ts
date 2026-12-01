import { isStackPath } from "./stackSections";

const feedRoutes = new Set([
  "/observatory",
  "/history",
  "/monitor",
  "/workspaces",
]);

// Stack is every path isStackPath names, its section views (/stack/<slug>, U5) included.
export const visibleRoute = (
  path: string,
  visibility: string,
  scope: "stack" | "feed",
) => {
  const route = path.replace(/\/$/, "") || "/";
  return (
    visibility !== "hidden" &&
    (isStackPath(route) || (scope === "feed" && feedRoutes.has(route)))
  );
};
