/**
 * The Station is project-agnostic. A framing (an eyebrow over the wordmark, a
 * tagline, a footer credit) is optional configuration for a particular
 * presentation, such as an article that embeds it. The default is none.
 */
export interface Framing {
  eyebrow?: string;
  tagline?: string;
  credit?: string;
}

export const NO_FRAMING: Framing = {};
