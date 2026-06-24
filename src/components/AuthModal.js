import React, { useState } from 'react';
import {
  FormField,
  Input,
  Button,
  SpaceBetween,
  Alert,
  Box,
  Container,
  Header,
} from '@cloudscape-design/components';
import { signIn, signUp, confirmSignUp, completeNewPassword } from '../auth/auth';

function AuthModal({ onAuthSuccess }) {
  const [mode, setMode] = useState('signIn');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [confirmationCode, setConfirmationCode] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirmNewPassword, setConfirmNewPassword] = useState('');
  const [cognitoUser, setCognitoUser] = useState(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);

  const handleSignIn = async (e) => {
    if (e) e.preventDefault();
    setError('');
    setLoading(true);
    try {
      const result = await signIn(email, password);
      if (result.challengeName === 'NEW_PASSWORD_REQUIRED') {
        setCognitoUser(result.cognitoUser);
        setMode('newPassword');
        setPassword('');
      } else {
        onAuthSuccess(result);
      }
    } catch (err) {
      setError(typeof err === 'string' ? err : err.message || 'Sign-in failed.');
    } finally {
      setLoading(false);
    }
  };

  const handleNewPassword = async (e) => {
    if (e) e.preventDefault();
    setError('');
    if (newPassword !== confirmNewPassword) {
      setError('Passwords do not match.');
      return;
    }
    setLoading(true);
    try {
      const session = await completeNewPassword(cognitoUser, newPassword);
      onAuthSuccess(session);
    } catch (err) {
      setError(typeof err === 'string' ? err : err.message || 'Failed to set new password.');
    } finally {
      setLoading(false);
    }
  };

  const handleSignUp = async (e) => {
    if (e) e.preventDefault();
    setError('');
    if (password !== confirmPassword) {
      setError('Passwords do not match.');
      return;
    }
    setLoading(true);
    try {
      await signUp(email, password);
      setMode('confirm');
    } catch (err) {
      setError(typeof err === 'string' ? err : err.message || 'Sign-up failed.');
    } finally {
      setLoading(false);
    }
  };

  const handleConfirm = async (e) => {
    if (e) e.preventDefault();
    setError('');
    setLoading(true);
    try {
      await confirmSignUp(email, confirmationCode);
      setMode('signIn');
      setPassword('');
      setConfirmPassword('');
      setConfirmationCode('');
    } catch (err) {
      setError(typeof err === 'string' ? err : err.message || 'Confirmation failed.');
    } finally {
      setLoading(false);
    }
  };

  const renderSignIn = () => (
    <form onSubmit={handleSignIn}>
      <SpaceBetween direction="vertical" size="l">
        <FormField label="Email">
          <Input
            type="email"
            value={email}
            onChange={({ detail }) => setEmail(detail.value)}
            placeholder="Enter your email"
          />
        </FormField>
        <FormField label="Password">
          <Input
            type="password"
            value={password}
            onChange={({ detail }) => setPassword(detail.value)}
            placeholder="Enter your password"
          />
        </FormField>
        <Button variant="primary" loading={loading} onClick={handleSignIn}>
          Sign in
        </Button>
        <Box textAlign="center">
          <Button variant="link" onClick={() => { setError(''); setMode('signUp'); }}>
            Don't have an account? Sign up
          </Button>
        </Box>
      </SpaceBetween>
    </form>
  );

  const renderSignUp = () => (
    <form onSubmit={handleSignUp}>
      <SpaceBetween direction="vertical" size="l">
        <FormField label="Email">
          <Input
            type="email"
            value={email}
            onChange={({ detail }) => setEmail(detail.value)}
            placeholder="Enter your email"
          />
        </FormField>
        <FormField label="Password">
          <Input
            type="password"
            value={password}
            onChange={({ detail }) => setPassword(detail.value)}
            placeholder="Create a password"
          />
        </FormField>
        <FormField label="Confirm Password">
          <Input
            type="password"
            value={confirmPassword}
            onChange={({ detail }) => setConfirmPassword(detail.value)}
            placeholder="Confirm your password"
          />
        </FormField>
        <Button variant="primary" loading={loading} onClick={handleSignUp}>
          Sign up
        </Button>
        <Box textAlign="center">
          <Button variant="link" onClick={() => { setError(''); setMode('signIn'); }}>
            Already have an account? Sign in
          </Button>
        </Box>
      </SpaceBetween>
    </form>
  );

  const renderConfirm = () => (
    <form onSubmit={handleConfirm}>
      <SpaceBetween direction="vertical" size="l">
        <Box>A confirmation code has been sent to your email.</Box>
        <FormField label="Confirmation Code">
          <Input
            value={confirmationCode}
            onChange={({ detail }) => setConfirmationCode(detail.value)}
            placeholder="Enter confirmation code"
          />
        </FormField>
        <Button variant="primary" loading={loading} onClick={handleConfirm}>
          Confirm
        </Button>
        <Box textAlign="center">
          <Button variant="link" onClick={() => { setError(''); setMode('signIn'); }}>
            Back to sign in
          </Button>
        </Box>
      </SpaceBetween>
    </form>
  );

  const renderNewPassword = () => (
    <form onSubmit={handleNewPassword}>
      <SpaceBetween direction="vertical" size="l">
        <Box>Your administrator created your account. Please set a new password to continue.</Box>
        <FormField label="New Password">
          <Input
            type="password"
            value={newPassword}
            onChange={({ detail }) => setNewPassword(detail.value)}
            placeholder="Enter new password"
          />
        </FormField>
        <FormField label="Confirm New Password">
          <Input
            type="password"
            value={confirmNewPassword}
            onChange={({ detail }) => setConfirmNewPassword(detail.value)}
            placeholder="Confirm new password"
          />
        </FormField>
        <Button variant="primary" loading={loading} onClick={handleNewPassword}>
          Set Password
        </Button>
      </SpaceBetween>
    </form>
  );

  const titles = {
    signIn: 'Sign In',
    signUp: 'Create Account',
    confirm: 'Confirm Your Email',
    newPassword: 'Set New Password',
  };

  return (
    <Box padding={{ top: 'xxxl' }}>
      <Box margin={{ left: 'auto', right: 'auto' }} display="block">
        <div style={{ maxWidth: '400px', margin: '0 auto' }}>
          <Container header={<Header variant="h2">{titles[mode]}</Header>}>
            <SpaceBetween direction="vertical" size="l">
              {error && (
                <Alert type="error" dismissible onDismiss={() => setError('')}>
                  {error}
                </Alert>
              )}
              {mode === 'signIn' && renderSignIn()}
              {mode === 'signUp' && renderSignUp()}
              {mode === 'confirm' && renderConfirm()}
              {mode === 'newPassword' && renderNewPassword()}
            </SpaceBetween>
          </Container>
        </div>
      </Box>
    </Box>
  );
}

export default AuthModal;
