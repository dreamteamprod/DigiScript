import { escape } from 'lodash';
import { useToast } from 'vue-toast-notification';
import type { ToastPluginApi, ToastProps } from 'vue-toast-notification';

const plugin = useToast({ position: 'top-right' });

// vue-toast-notification renders a message as HTML. Messages often include text which a
// user or another show supplied (a style description, a server error), so escape every one
// here rather than trusting each call site to.
const escaped =
  (show: (message: string, options?: ToastProps) => ReturnType<ToastPluginApi['success']>) =>
  (message: string, options?: ToastProps) =>
    show(escape(message), options);

export const toast: Pick<ToastPluginApi, 'success' | 'error' | 'info' | 'warning' | 'clear'> = {
  success: escaped((message, options) => plugin.success(message, options)),
  error: escaped((message, options) => plugin.error(message, options)),
  info: escaped((message, options) => plugin.info(message, options)),
  warning: escaped((message, options) => plugin.warning(message, options)),
  clear: () => plugin.clear(),
};
