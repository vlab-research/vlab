import React, { Fragment, useState } from 'react';
import { Dialog, Transition } from '@headlessui/react';
import PrimaryButton from '../../../../components/PrimaryButton';

// The scope presets for the create flow. "Full access" is an explicit '*' that
// the table badges, not an omission. The agent preset runs recruitment
// end-to-end: writing the recruitment conf already decides what the optimizer
// will spend a few hours later, so optimize:write is included rather than
// pretending a study-only key cannot spend money.
const PRESETS = [
  {
    id: 'agent',
    label: 'Agent — manage recruitment',
    scopes: ['studies:write', 'stats:read', 'responses:read', 'meta:read', 'optimize:write'],
    description:
      'Write every conf, read progress and results, read the Meta ' +
      'estate, and run the optimizer — including launching ads and ' +
      'spending money. Cannot manage API keys.',
  },
  {
    id: 'readonly',
    label: 'Read-only',
    scopes: ['studies:read', 'stats:read'],
    description: 'See studies and their progress. Change nothing.',
  },
  {
    id: 'custom',
    label: 'Custom…',
    scopes: [],
    description: 'Pick exactly what this key may do.',
  },
  {
    id: 'full',
    label: 'Full access — not recommended',
    scopes: ['*'],
    description: 'Everything, including spending money and minting keys.',
  },
];

const RESOURCES = ['studies', 'responses', 'stats', 'optimize', 'meta', 'auth'];

type CreateApiKeyModalProps = {
  open: boolean;
  setOpen: React.Dispatch<React.SetStateAction<boolean>>;
  onCreate: (name: string, scopes: string[]) => Promise<void>;
};

const CreateApiKeyModal: React.FC<CreateApiKeyModalProps> = ({
  open,
  setOpen,
  onCreate,
}) => {
  const [name, setName] = useState('');
  const [presetId, setPresetId] = useState('agent');
  const [customScopes, setCustomScopes] = useState<string[]>([]);
  const [creating, setCreating] = useState(false);

  const preset = PRESETS.find(p => p.id === presetId) || PRESETS[0];
  const isCustom = preset.id === 'custom';

  const scopesForPreset = (): string[] => {
    if (isCustom) return customScopes;
    return preset.scopes;
  };

  const toggleCustomScope = (scope: string) => {
    setCustomScopes(prev =>
      prev.includes(scope) ? prev.filter(s => s !== scope) : [...prev, scope]
    );
  };

  const reset = () => {
    setName('');
    setPresetId('agent');
    setCustomScopes([]);
    setCreating(false);
  };

  const handleOnClose = () => {
    setOpen(false);
    reset();
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim() || creating) return;

    setCreating(true);
    try {
      await onCreate(name.trim(), scopesForPreset());
      setOpen(false);
      // The reveal modal takes it from here; reset only the name so the
      // scopes survive if the user opens the modal again mid-flow.
      setName('');
      setPresetId('agent');
      setCustomScopes([]);
    } finally {
      setCreating(false);
    }
  };

  return (
    <Transition.Root show={open} as={Fragment}>
      <Dialog as="div" className="relative z-10" onClose={handleOnClose}>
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
        <div className="fixed inset-0 z-10 overflow-y-auto">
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
              <Dialog.Panel className="relative transform rounded-lg bg-white text-left shadow-xl transition-all sm:my-8 sm:w-full sm:max-w-lg">
                <form onSubmit={handleSubmit} className="bg-white px-6 py-5">
                  <Dialog.Title
                    as="h3"
                    className="text-base font-semibold leading-6 text-gray-700"
                  >
                    New API key
                  </Dialog.Title>

                  <label className="block mt-4 text-sm font-medium text-gray-700">
                    Name
                    <input
                      type="text"
                      name="key-name"
                      data-testid="api-key-name"
                      value={name}
                      onChange={e => setName(e.target.value)}
                      className="mt-1 block w-full rounded-md border-gray-300 shadow-sm focus:border-indigo-500 focus:ring-indigo-500 sm:text-sm"
                      placeholder="hpv-agent"
                    />
                  </label>

                  <fieldset className="mt-4">
                    <legend className="text-sm font-medium text-gray-700">
                      Scopes
                    </legend>
                    <div className="mt-2 space-y-2">
                      {PRESETS.map(p => (
                        <label
                          key={p.id}
                          className="flex items-start"
                          data-testid="api-key-preset"
                        >
                          <input
                            type="radio"
                            name="api-key-preset"
                            data-testid={`api-key-preset-${p.id}`}
                            checked={presetId === p.id}
                            onChange={() => setPresetId(p.id)}
                            className="mt-1 focus:ring-indigo-500 h-4 w-4 text-indigo-600 border-gray-300"
                          />
                          <span className="ml-3">
                            <span className="block text-sm text-gray-900">
                              {p.label}
                            </span>
                            <span className="block text-xs text-gray-500">
                              {p.description}
                            </span>
                            {presetId === p.id && p.id !== 'custom' && (
                              <span className="block text-xs text-gray-400 font-mono mt-0.5">
                                {p.scopes.join(', ')}
                              </span>
                            )}
                          </span>
                        </label>
                      ))}
                    </div>

                    {isCustom && (
                      <div
                        className="mt-3 grid grid-cols-2 gap-2"
                        data-testid="api-key-custom-scopes"
                      >
                        {RESOURCES.map(resource =>
                          ['read', 'write'].map(action => {
                            const scope = `${resource}:${action}`;
                            return (
                              <label
                                key={scope}
                                className="flex items-center text-xs text-gray-700"
                              >
                                <input
                                  type="checkbox"
                                  checked={customScopes.includes(scope)}
                                  onChange={() => toggleCustomScope(scope)}
                                  className="mr-2 focus:ring-indigo-500 h-4 w-4 text-indigo-600 border-gray-300 rounded"
                                />
                                {scope}
                              </label>
                            );
                          })
                        )}
                      </div>
                    )}
                  </fieldset>

                  <p className="mt-4 text-xs text-gray-500" data-testid="api-key-life-note">
                    Every key works for 365 days. There is no shorter lifetime —
                    rotate or revoke a key to end it sooner. The secret is
                    shown exactly once, when it is minted.
                  </p>

                  <div className="mt-5 flex flex-row-reverse gap-2">
                    <PrimaryButton
                      type="submit"
                      testId="create-api-key"
                      disabled={!name.trim() || (isCustom && customScopes.length === 0)}
                      loading={creating}
                    >
                      Create key
                    </PrimaryButton>
                    <button
                      type="button"
                      onClick={handleOnClose}
                      className="text-sm font-medium text-gray-600 hover:text-gray-800 py-2 px-3"
                    >
                      Cancel
                    </button>
                  </div>
                </form>
              </Dialog.Panel>
            </Transition.Child>
          </div>
        </div>
      </Dialog>
    </Transition.Root>
  );
};

export default CreateApiKeyModal;
