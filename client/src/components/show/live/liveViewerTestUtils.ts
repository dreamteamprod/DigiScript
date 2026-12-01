/**
 * Shared scaffolding for the live script viewer tests (`ScriptLineViewer` and
 * `ScriptLineViewerCompact` take the same props): line and act fixtures, and a mount helper
 * with the shared teardown. Not a test file itself.
 */
import { afterEach, beforeEach } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { mount, type VueWrapper } from '@vue/test-utils';
import type { Component } from 'vue';
import { layoutStubs } from '../config/script/testStubs';
import { LINE_TYPES } from '@/constants/lineTypes';
import { useScriptStore } from '@/stores/script';
import type { ScriptLine, ScriptCut, StageDirectionStyle } from '@/types/api/script';
import type { Act, Scene, Character, CharacterGroup } from '@/types/api/show';
import type { Cue, CueType } from '@/types/api/cues';

/** The props both live viewers declare (type-checking does not see .vue props). */
export interface ViewerProps {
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
  stageDirectionStyleOverrides: StageDirectionStyle[];
  isScriptLeader: boolean;
  cueAddMode: boolean;
}

export function makeLine(id: number, actId: number, text: string, page = 1): ScriptLine {
  return {
    id,
    act_id: actId,
    scene_id: actId,
    page,
    line_type: LINE_TYPES.DIALOGUE,
    stage_direction_style_id: null,
    line_parts: [
      {
        id,
        line_id: id,
        part_index: 0,
        character_id: null,
        character_group_id: null,
        line_text: text,
      },
    ],
  };
}

export function makeAct(id: number, intervalAfter: boolean): Act {
  return {
    id,
    show_id: 1,
    name: `Act ${id}`,
    interval_after: intervalAfter,
    first_scene: null,
    next_act: null,
    previous_act: null,
  };
}

/** Act 1 has an interval after it; Act 2 does not. */
export const ACTS_WITH_INTERVAL: Act[] = [makeAct(1, true), makeAct(2, false)];
export const ACTS_WITHOUT_INTERVAL: Act[] = [makeAct(1, false), makeAct(2, false)];

/** Props for a Act 2 line that follows an Act 1 line. */
export function baseProps(overrides: Partial<ViewerProps> = {}): ViewerProps {
  return {
    line: makeLine(2, 2, 'Second act line'),
    lineIndex: 1,
    previousLine: makeLine(1, 1, 'First act line'),
    previousLineIndex: 0,
    acts: ACTS_WITH_INTERVAL,
    scenes: [],
    characters: [],
    characterGroups: [],
    cueTypes: [],
    cues: [],
    cuts: [],
    stageDirectionStyles: [],
    stageDirectionStyleOverrides: [],
    isScriptLeader: true,
    cueAddMode: false,
    ...overrides,
  };
}

/**
 * Props for an Act 2 line whose raw previous line is a fully cut Act 2 line, with an Act 1 line
 * before that. Seeds the script store, so call it after Pinia is active (inside a test).
 */
export function cutLineBetweenActsProps(): Partial<ViewerProps> {
  const first = makeLine(1, 1, 'First act line');
  const cutLineId = 2; // makeLine gives its single part the same id as the line
  const cutLine = makeLine(cutLineId, 2, 'Cut line');
  const current = makeLine(3, 2, 'Current line');
  useScriptStore().script = { '1': [first, cutLine, current] };
  return {
    line: current,
    previousLine: cutLine,
    previousLineIndex: 1,
    cuts: [cutLineId],
  };
}

/**
 * Registers the Pinia setup and wrapper teardown for a describe block and returns a mount
 * function that tracks the wrapper it creates (a second mount in one test replaces the first).
 */
export function useLiveViewerMount(component: Component) {
  let wrapper: VueWrapper | null = null;

  beforeEach(() => {
    setActivePinia(createPinia());
  });

  afterEach(() => {
    wrapper?.unmount();
    wrapper = null;
  });

  return (overrides: Partial<ViewerProps> = {}): VueWrapper => {
    wrapper?.unmount();
    wrapper = mount(component, { props: baseProps(overrides), global: { stubs: layoutStubs } });
    return wrapper;
  };
}
