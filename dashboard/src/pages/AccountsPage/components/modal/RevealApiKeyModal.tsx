import React, { Fragment, useState } from 'react';
import { Dialog, Transition } from '@headlessui/react';
import PrimaryButton from '../../../../components/PrimaryButton';

type RevealApiKeyModalProps = {
  token: string | null;
  onClose: () => void;
};

const RevealApiKeyModal: React.FC<RevealApiKeyModalProps> = ({
  token,
  onClose,
}) => {
  const [hasCopied, setHasCopied] = useState(false);

  const copyToClipboard = async () => {
    try {
      await navigator.clipboard.writeText(token || '');
      setHasCopied(true);
    } catch {
      setHasCopied(false);
    }
  };

  return (
    <Transition.Root show={token !== null} as={Fragment}>
      <Dialog as="div" className="relative z-20" onClose={onClose}>
        <Transition.Child
          as={Fragment}
          enter="ease-out duration-300"
          enterFrom="opacity-0"
          enterTo="opacity-100"
          leave="ease-in duration-200"
          leaveFrom="opacity-100"
          leaveTo="opacity-0"
        >
          <div className="fixed inset-0 bg-gray-500 bg-opacity-75 transition-opacity" />
        </Transition.Child>
        <div className="fixed inset-0 z-20 overflow-y-auto">
          <div className="flex min-h-full items-center justify-center p-4">
            <Transition.Child
              as={Fragment}
              enter="ease-out duration-300"
              enterFrom="opacity-0 translate-y-4 sm:translate-y-0 sm:scale-95"
              enterTo="opacity-100 translate-y-0 sm:scale-100"
              leave="ease-in duration-200"
              leaveFrom="opacity-100 translate-y-0 sm:scale-100"
              leaveTo="opacity-0 translate-y-4 sm:translate-y-0 sm:scale-95"
            >
              <Dialog.Panel className="relative transform rounded-lg bg-white px-6 pb-6 pt-5 text-left shadow-xl sm:my-8 sm:max-w-lg sm:w-full">
                <Dialog.Title
                  as="h3"
                  className="text-base font-semibold leading-6 text-gray-900"
                >
                  Your API key is ready
                </Dialog.Title>
                <div className="mt-3">
                  <p className="text-sm text-gray-600">
                    This is the only time you&apos;ll see it. Copy it now and
                    store it somewhere safe.
                  </p>
                </div>
                <div className="mt-3 flex items-center justify-between rounded-md bg-gray-100 px-4 py-3">
                  <code
                    data-testid="revealed-api-key"
                    className="block text-sm font-mono text-gray-800 break-all"
                  >
                    {token}
                  </code>
                </div>
                <div className="mt-5 flex flex-row-reverse gap-2">
                  <PrimaryButton onClick={copyToClipboard} testId="copy-api-key">
                    {hasCopied ? 'Copied!' : 'Copy'}
                  </PrimaryButton>
                  <button
                    type="button"
                    data-testid="dismiss-api-key"
                    onClick={onClose}
                    className="text-sm font-medium text-gray-600 hover:text-gray-800 py-2 px-3"
                  >
                    Done
                  </button>
                </div>
              </Dialog.Panel>
            </Transition.Child>
          </div>
        </div>
      </Dialog>
    </Transition.Root>
  );
};

export default RevealApiKeyModal;
