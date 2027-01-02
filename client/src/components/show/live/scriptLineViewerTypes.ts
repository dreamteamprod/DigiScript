import type { ScriptLine, ScriptCut, StageDirectionStyle } from '@/types/api/script';
import type { StageDirectionStyleOverride } from '@/types/api/user';
import type { Act, Scene, Character, CharacterGroup } from '@/types/api/show';
import type { Cue, CueType } from '@/types/api/cues';

/** The contract shared by `ScriptLineViewer` and `ScriptLineViewerCompact`. */
export interface ScriptLineViewerProps {
  line: ScriptLine;
  lineIndex: number;
  previousLine: ScriptLine | null;
  previousLineIndex: number | null;
  acts: Act[];
  scenes: Scene[];
  characters: Character[];
  characterGroups: CharacterGroup[];
  cueTypes: CueType[];
  cues: Cue[];
  cuts: ScriptCut[];
  stageDirectionStyles: StageDirectionStyle[];
  stageDirectionStyleOverrides: StageDirectionStyleOverride[];
  isScriptLeader: boolean;
  cueAddMode: boolean;
  spacingBefore?: number;
}

export type ScriptLineViewerEmits = {
  'last-line-change': [page: number, lineIndex: number];
  'first-line-change': [page: number, lineIndex: number, previousLineRef: string | null];
  'start-interval': [actId: number];
  'add-cue': [lineId: number];
};
