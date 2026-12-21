/**
 * Shared scaffolding for the live script viewer tests (`ScriptLineViewer` and
 * `ScriptLineViewerCompact` take the same props): line and act fixtures, and a mount helper
 * with the shared teardown. Not a test file itself.
 */
import { afterEach, beforeEach, expect, it } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { mount, type VueWrapper } from '@vue/test-utils';
import type { Component } from 'vue';
import { layoutStubs } from '../config/script/testStubs';
import { LINE_TYPES } from '@/constants/lineTypes';
import { useScriptStore } from '@/stores/script';
import type { ScriptLine, ScriptCut, StageDirectionStyle } from '@/types/api/script';
import type { StageDirectionStyleOverride } from '@/types/api/user';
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
  stageDirectionStyleOverrides: StageDirectionStyleOverride[];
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
 * Props for the last of `lines` (the current line), whose raw previous line is the one before it.
 * `cutIds` are line ids whose single part is cut (makeLine gives each line one part with the same
 * id). Seeds the script store, grouping lines by page, so call it after Pinia is active.
 */
export function cutWalkProps(lines: ScriptLine[], cutIds: number[]): Partial<ViewerProps> {
  const pages: Record<string, ScriptLine[]> = {};
  for (const l of lines) {
    const key = String(l.page);
    pages[key] = [...(pages[key] ?? []), l];
  }
  useScriptStore().script = pages;
  const current = lines.at(-1)!;
  const previousLine = lines.at(-2)!;
  return {
    line: current,
    previousLine,
    previousLineIndex: pages[String(previousLine.page)].indexOf(previousLine),
    cuts: cutIds,
  };
}

/**
 * An Act 1 line, then a fully cut Act 2 line, then the current Act 2 line: the raw previous line
 * is Act 2 but the line that counts is Act 1.
 */
export function cutLineBetweenActsProps(): Partial<ViewerProps> {
  return cutWalkProps(
    [makeLine(1, 1, 'First act line'), makeLine(2, 2, 'Cut line'), makeLine(3, 2, 'Current line')],
    [2]
  );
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

/** The Start Interval button in both viewers. */
export const START_INTERVAL = '[data-testid="start-interval"]';

type MountViewer = (overrides?: Partial<ViewerProps>) => VueWrapper;

/**
 * The interval banner behaviour both viewers share (the gate, the label, the Start Interval
 * payload and reactivity to late-arriving acts). Call inside a describe block with the mount
 * function from `useLiveViewerMount`; each test file keeps only its layout-specific tests.
 */
export function registerSharedIntervalTests(mountViewer: MountViewer): void {
  it('names the act just ended in a solid amber block, not a BAlert', () => {
    const wrapper = mountViewer();
    expect(wrapper.find('.interval-banner-block h3').text()).toBe('Act 1 - Interval');
    expect(wrapper.find('.alert').exists()).toBe(false);
  });

  it('shows neither banner nor Start Interval when the previous act has no interval', () => {
    const wrapper = mountViewer({ acts: ACTS_WITHOUT_INTERVAL });
    expect(wrapper.find('.interval-banner-block').exists()).toBe(false);
    expect(wrapper.text()).not.toContain('Start Interval');
  });

  it('shows no banner without a previous line, or when the previous act is missing', () => {
    expect(mountViewer({ previousLine: null }).find('.interval-banner-block').exists()).toBe(false);
    const missing = mountViewer({ acts: [makeAct(2, false)] });
    expect(missing.find('.interval-banner-block').exists()).toBe(false);
  });

  it('shows Start Interval only to the script leader, and emits the act just ended', async () => {
    const leader = mountViewer();
    expect(leader.get(START_INTERVAL).text()).toBe('Start Interval');
    await leader.get(START_INTERVAL).trigger('click');
    expect(leader.emitted('start-interval')).toEqual([[1]]);
    const follower = mountViewer({ isScriptLeader: false });
    expect(follower.find('.interval-banner-block').exists()).toBe(true);
    expect(follower.find(START_INTERVAL).exists()).toBe(false);
  });

  it('shows the banner once acts arrive after the first render (v-once check)', async () => {
    const wrapper = mountViewer({ acts: [] });
    expect(wrapper.find('.interval-banner-block').exists()).toBe(false);
    await wrapper.setProps({ acts: ACTS_WITH_INTERVAL });
    expect(wrapper.find('.interval-banner-block').exists()).toBe(true);
  });

  it('names the act of the last line that is not fully cut', async () => {
    // The raw previous line is a cut Act 2 line (no interval); the line that counts is Act 1.
    const wrapper = mountViewer(cutLineBetweenActsProps());
    expect(wrapper.find('.interval-banner-block h3').text()).toBe('Act 1 - Interval');
    await wrapper.get(START_INTERVAL).trigger('click');
    expect(wrapper.emitted('start-interval')).toEqual([[1]]);
  });
}
