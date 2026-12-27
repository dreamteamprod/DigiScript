import { LINE_TYPES } from '@/constants/lineTypes';
import { DEFAULT_USER_SETTINGS } from '@/constants/userSettings';
import { TEXT_ALIGNMENT_CSS } from '@/constants/textAlignment';
import type { TextAlignment } from '@/constants/textAlignment';
import type { ScriptLine, StageDirectionStyle } from '@/types/api/script';
import type { StageDirectionStyleOverride, StageDirectionStyleSettings } from '@/types/api/user';

function getStageDirectionStyle(
  line: ScriptLine,
  styles: StageDirectionStyle[],
  overrides: StageDirectionStyleOverride[]
): StageDirectionStyleSettings | null {
  if (line.line_type !== LINE_TYPES.STAGE_DIRECTION) return null;
  const style = styles.find((s) => s.id === line.stage_direction_style_id) ?? null;
  if (!style) return null;
  const override = overrides.find((o) => o.settings.id === style.id);
  return override ? override.settings : style;
}

function stageDirectionStyling(
  style: StageDirectionStyleSettings | null,
  defaultColors?: { background_colour?: string | null; text_colour?: string | null }
): Record<string, string> {
  if (!style) {
    const result: Record<string, string> = {
      'background-color': defaultColors?.background_colour ?? 'darkslateblue',
      'font-style': 'italic',
    };
    if (defaultColors?.text_colour) result['color'] = defaultColors.text_colour;
    return result;
  }
  const result: Record<string, string> = {
    'font-weight': style.bold ? 'bold' : 'normal',
    'font-style': style.italic ? 'italic' : 'normal',
    'text-decoration-line': style.underline ? 'underline' : 'none',
    color: style.text_colour ?? '',
  };
  if (style.enable_background_colour) result['background-color'] = style.background_colour ?? '';
  return result;
}

function scriptTextAlign(userSettings: Record<string, unknown>): string {
  const alignment =
    (userSettings?.script_text_alignment as TextAlignment) ??
    DEFAULT_USER_SETTINGS.script_text_alignment;
  return TEXT_ALIGNMENT_CSS[alignment] || 'center';
}

export function useScriptDisplay() {
  return { getStageDirectionStyle, stageDirectionStyling, scriptTextAlign };
}
