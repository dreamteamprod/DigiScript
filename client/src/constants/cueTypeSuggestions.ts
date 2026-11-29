export interface SuggestedCueType {
  prefix: string;
  description: string;
  colour: string;
}

/** Common cue types offered on a first visit, before any exist. */
export const SUGGESTED_CUE_TYPES: SuggestedCueType[] = [
  { prefix: 'LX', description: 'Lighting', colour: '#ffd23f' },
  { prefix: 'SND', description: 'Sound', colour: '#2563c9' },
  { prefix: 'FLY', description: 'Flys', colour: '#a8327f' },
  { prefix: 'VID', description: 'Video', colour: '#17744f' },
];

export interface ColourPreset {
  name: string;
  colour: string;
}

/** The swatches offered when choosing a cue type's colour. */
export const CUE_COLOUR_PRESETS: ColourPreset[] = [
  { name: 'Yellow', colour: '#ffd23f' },
  { name: 'Blue', colour: '#2563c9' },
  { name: 'Magenta', colour: '#a8327f' },
  { name: 'Green', colour: '#17744f' },
  { name: 'Red', colour: '#b3261e' },
  { name: 'Orange', colour: '#ff8c1a' },
  { name: 'Purple', colour: '#6f42c1' },
  { name: 'Grey', colour: '#adb5bd' },
];

/** Whether two colours are the same, ignoring case. */
export function sameColour(a: string | null | undefined, b: string | null | undefined): boolean {
  return !!a && !!b && a.toLowerCase() === b.toLowerCase();
}
