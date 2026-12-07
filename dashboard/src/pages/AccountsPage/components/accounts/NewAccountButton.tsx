import PrimaryButton from '../../../../components/PrimaryButton';

type NewAccountButtonProps = {
  testId: string;
  open: boolean;
  setOpen: React.Dispatch<React.SetStateAction<boolean>>;
};

const NewAccountButton: React.FC<NewAccountButtonProps> = ({
  testId,
  open,
  setOpen,
}) => {
  const onClick = (e: any) => {
    setOpen(!open);
  };

  return (
    <PrimaryButton
      leftIcon="PlusCircleIcon"
      size="200"
      testId={testId}
      onClick={(e: any) => onClick(e)}
    >
      New account
    </PrimaryButton>
  );
};

export default NewAccountButton;
