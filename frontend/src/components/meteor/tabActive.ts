import { createContext, useContext } from "react";

/** Whether the Meteor tab a panel sits in is the one shown. Visited tabs stay mounted (no reload,
 *  state kept) but hidden, and their polling effects return early while hidden — add `active` to
 *  the effect's deps so polling resumes at once when the tab is shown again. True elsewhere. */
export const TabActive = createContext(true);
export const useTabActive = (): boolean => useContext(TabActive);
