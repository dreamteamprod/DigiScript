import { escape } from 'lodash';
import { useToast } from 'vue-toast-notification';
import type { ToastPluginApi, ToastProps } from 'vue-toast-notification';

const plugin = useToast({ position: 'top-right' });

// vue-toast-notification renders a message as HTML. Some messages include text from users,
// other shows or the server (a style description, an error), so escape every one here rather
// than trusting each call site to. ESLint stops other files importing the library directly.
const escaped =
  (show: (message: string, options?: ToastProps) => ReturnType<ToastPluginApi['success']>) =>
  (message: string, options?: ToastProps) => {
    // The library merges options over the message, so set it there too
    const text = escape(message);
    // Spread into a variable first: an inline literal with `message` fails type-checking
    const withMessage = { ...options, message: text };
    return show(text, withMessage);
  };

export const toast: Pick<ToastPluginApi, 'success' | 'error' | 'info' | 'warning' | 'clear'> = {
  success: escaped((message, options) => plugin.success(message, options)),
  error: escaped((message, options) => plugin.error(message, options)),
  info: escaped((message, options) => plugin.info(message, options)),
  warning: escaped((message, options) => plugin.warning(message, options)),
  clear: () => plugin.clear(),
};

// Lets the E2E suite clear the screen instead of waiting out each toast. It can't click them,
// as a click anywhere closes an open dropdown menu.
window.addEventListener('digiscript:clear-toasts', () => toast.clear());
