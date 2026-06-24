import { useState, useRef, useEffect } from "react";
import { AppLayout, SideNavigation } from '@cloudscape-design/components';
import TopNavigation from "@cloudscape-design/components/top-navigation";
import VoiceAgent from './VoiceAgent';
import AuthModal from './components/AuthModal';
import { configureAuth, getCurrentSession, signOut } from './auth/auth';
import { configureCredentials, clearCredentials } from './auth/awsCredentials';
import './App.css';

const ITEMS = [
  {
    type: "link",
    text: "Voice Chat",
    id: "voice-chat",
    href: "#/voice-chat",
  }
];

function App() {
  const [currentPage, setCurrentPage] = useState("voice-chat");
  const [navigationOpen, setNavigationOpen] = useState(false);
  const [activeNavHref, setActiveNavHref] = useState("#/voice-chat");
  const [displayTopMenu] = useState(window.self === window.top);
  const [isAuthenticated, setIsAuthenticated] = useState(false);
  const [authSession, setAuthSession] = useState(null);

  const appLayout = useRef();

  useEffect(() => {
    async function initAuth() {
      try {
        const userPoolId = process.env.REACT_APP_USER_POOL_ID;
        const clientId = process.env.REACT_APP_USER_POOL_CLIENT_ID;
        const identityPoolId = process.env.REACT_APP_IDENTITY_POOL_ID;
        const region = process.env.REACT_APP_REGION;

        configureAuth({ userPoolId, clientId });
        configureCredentials({ identityPoolId, region, userPoolId });

        const session = await getCurrentSession();
        if (session) {
          setAuthSession(session);
          setIsAuthenticated(true);
        }
      } catch (err) {
        // Configuration or session restore failed — stay unauthenticated
        console.error('Auth initialization failed:', err);
      }
    }
    initAuth();
  }, []);

  const handleAuthSuccess = (session) => {
    setAuthSession(session);
    setIsAuthenticated(true);
  };

  const handleSignOut = () => {
    signOut();
    clearCredentials();
    setAuthSession(null);
    setIsAuthenticated(false);
  };

  const handleNavigationChange = () => {
    setNavigationOpen(!navigationOpen);
  };

  const handleNavItemClick = e => {
    setCurrentPage(e.detail.id);
    setActiveNavHref("#/" + e.detail.id);
  };

  const handleTopClick = e => {
    setCurrentPage("voice-chat");
    setActiveNavHref("#/voice-chat");
    setNavigationOpen(false);
  };

  if (!isAuthenticated) {
    return <AuthModal onAuthSuccess={handleAuthSuccess} />;
  }

  const topNavUtilities = [];
  if (authSession?.email) {
    topNavUtilities.push({
      type: "menu-dropdown",
      text: authSession.email,
      iconName: "user-profile",
      items: [
        { id: "signout", text: "Sign out" }
      ],
      onItemClick: ({ detail }) => {
        if (detail.id === "signout") {
          handleSignOut();
        }
      }
    });
  }

  return (
    <div>
      {displayTopMenu && (
        <TopNavigation
          identity={{
            href: "#",
            title: "AWS Strands Nova Voice Assistant",
            onFollow: handleTopClick
          }}
          utilities={topNavUtilities}
          i18nStrings={{
            searchIconAriaLabel: "Search",
            searchDismissIconAriaLabel: "Close search",
            overflowMenuTriggerText: "More",
            overflowMenuTitleText: "All",
            overflowMenuBackIconAriaLabel: "Back",
            overflowMenuDismissIconAriaLabel: "Close menu"
          }}
        />
      )}
      <AppLayout
        headerSelector="#header"
        ref={appLayout}
        contentType="table"
        navigationOpen={navigationOpen}
        onNavigationChange={handleNavigationChange}
        navigation={
          <SideNavigation 
            items={ITEMS} 
            header={["AWS Voice Assistant"]} 
            activeHref={activeNavHref} 
            onFollow={handleNavItemClick} 
          />
        }
        navigationWidth={200}
        content={
          currentPage === "voice-chat" ? <VoiceAgent authSession={authSession} /> : <div />
        }
      />
    </div>
  );
}

export default App;
