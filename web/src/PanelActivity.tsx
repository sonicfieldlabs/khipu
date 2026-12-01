import { createContext, useContext } from "react";

/** Keep drafts and owner work mounted while optional section reads are inactive. */
export const PanelActivity = createContext(true);
export const usePanelActive = () => useContext(PanelActivity);
