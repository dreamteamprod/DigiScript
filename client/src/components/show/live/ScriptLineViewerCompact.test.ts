import { describe, it, expect, beforeEach, afterEach } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { mount, type VueWrapper } from '@vue/test-utils';
import ScriptLineViewerCompact from './ScriptLineViewerCompact.vue';
import { passthrough } from '../config/script/testStubs';
import { LINE_TYPES } from '@/constants/lineTypes';
import type { ScriptLine } from '@/types/api/script';

const stubs = {
  BContainer: passthrough('div'),
  BRow: passthrough('div'),
  BCol: passthrough('div'),
  BButtonGroup: passthrough('div'),
  BButton: passthrough('button'),
};

function line(id: number, actId: number, text: string): ScriptLine {
  return {
    id,
    act_id: actId,
    scene_id: actId,
    page: 1,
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
  } as unknown as ScriptLine;
}

function mountViewer(overrides: Record<string, unknown> = {}) {
  return mount(ScriptLineViewerCompact, {
    props: {
      line: line(2, 2, 'Second act line'),
      lineIndex: 1,
      previousLine: line(1, 1, 'First act line'),
      previousLineIndex: 0,
      acts: [
        { id: 1, name: 'Act 1', interval_after: true },
        { id: 2, name: 'Act 2', interval_after: false },
      ],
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
    } as never,
    global: { stubs },
  });
}

describe('ScriptLineViewerCompact interval banner', () => {
  let wrapper: VueWrapper | null = null;

  beforeEach(() => {
    setActivePinia(createPinia());
  });

  afterEach(() => {
    wrapper?.unmount();
    wrapper = null;
  });

  it('renders a full-width solid amber banner naming the act just ended', () => {
    wrapper = mountViewer();
    const banner = wrapper.find('.interval-banner-block');
    expect(banner.exists()).toBe(true);
    expect(banner.find('h3').text()).toBe('Act 1 - Interval');
    expect(wrapper.find('.alert').exists()).toBe(false);
    expect(wrapper.find('.interval-banner').attributes('cols')).toBe('12');
  });

  it('does not render a banner when the previous act has no interval', () => {
    wrapper = mountViewer({
      acts: [
        { id: 1, name: 'Act 1', interval_after: false },
        { id: 2, name: 'Act 2', interval_after: false },
      ],
    });
    expect(wrapper.find('.interval-banner-block').exists()).toBe(false);
  });

  it('places Start Interval below the banner, for the script leader only', () => {
    wrapper = mountViewer();
    const cols = wrapper.find('.interval-header').element.children;
    expect(cols[0].querySelector('.interval-banner-block')).not.toBeNull();
    expect(cols[1].querySelector('button')?.textContent).toContain('Start Interval');
    wrapper.unmount();
    wrapper = mountViewer({ isScriptLeader: false });
    expect(wrapper.find('.interval-banner-block').exists()).toBe(true);
    expect(wrapper.find('.interval-header button').exists()).toBe(false);
  });
});
