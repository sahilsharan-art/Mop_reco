import { createRouter, type ErrorComponentProps } from '@tanstack/react-router';
import { makeQueryClient, installPersistence } from './lib/queryClient';
import { Skeleton, SkeletonCards } from './components/ui';
import { routeTree } from './routeTree.gen';
// The router would scroll every new route to the top and restore per history entry; useScrollMemory (lib/uiState.ts) owns the scroll position instead.
// A function that returns false (not the boolean false) is what stops the router's reset-to-top on navigation: its onRendered handler returns before scrolling.
// With a plain `false` the handler is still subscribed and still scrolls to top (router-core scroll-restoration.ts, setupScrollRestoration).
let persistenceInstalled = false;
export function getRouter() { const queryClient=makeQueryClient(); if (typeof window !== 'undefined' && !persistenceInstalled) { persistenceInstalled = true; installPersistence(queryClient); } return createRouter({routeTree,context:{queryClient},scrollRestoration:() => false,defaultPendingComponent:PendingView,defaultPendingMs:1200,defaultPendingMinMs:300,defaultErrorComponent:ErrorView}); }
function PendingView() {return <main className="skeleton-page" role="status" aria-live="polite"><span className="visually-hidden">Loading the latest figures</span><SkeletonCards count={4} /><Skeleton rows={4} /><Skeleton rows={6} /></main>;}
function ErrorView({error,reset}:ErrorComponentProps) {return <main className="empty-state"><h1>Unable to open this page</h1><p>{error instanceof Error?error.message:'Please try again.'}</p><button onClick={reset}>Try again</button><a href="/login">Sign in</a></main>;}
declare module '@tanstack/react-router' { interface Register { router: ReturnType<typeof getRouter>; } }
