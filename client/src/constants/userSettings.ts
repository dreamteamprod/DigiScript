import { TEXT_ALIGNMENT } from '@/constants/textAlignment';
import type { UserSettings } from '@/types/api/user';

/**
 * The column defaults of UserSettings in server/models/user.py, used until the user's own
 * settings have loaded, or for a value which is missing from them. The settings which default
 * to nothing are left out.
 */
export const DEFAULT_USER_SETTINGS = {
  enable_script_auto_save: true,
  script_auto_save_interval: 10,
  cue_position_right: false,
  script_text_alignment: TEXT_ALIGNMENT.CENTER,
  console_log_level: 'WARN',
  character_mru_sort: false,
  character_combined_dropdown: false,
  show_current_cue_footer: true,
} satisfies Partial<UserSettings>;
