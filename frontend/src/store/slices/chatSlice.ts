import { createSlice, createAsyncThunk, PayloadAction } from '@reduxjs/toolkit';
import axios from 'axios';
import api from '../../lib/api';

function getErrorMessage(error: unknown, fallback: string): string {
  if (axios.isAxiosError(error)) {
    return error.response?.data?.detail || fallback;
  }
  return fallback;
}

export interface User {
  id: number;
  email: string;
  is_verified: boolean;
}

export interface Message {
  id: string;
  sender_id: number;
  receiver_id: number;
  content: string;
  type: string;
  file_url?: string | null;
  timestamp: string;
}

interface ChatState {
  searchResults: User[];
  recentChats: User[];
  activeChatUser: User | null;
  activeUserPresence: 'online' | 'offline' | 'unknown';
  messages: Message[];
  loading: boolean;
  uploadingFile: boolean;
  error: string | null;
  uploadError: string | null;
}

const initialState: ChatState = {
  searchResults: [],
  recentChats: [],
  activeChatUser: null,
  activeUserPresence: 'unknown',
  messages: [],
  loading: false,
  uploadingFile: false,
  error: null,
  uploadError: null,
};

// Search users
export const searchUsers = createAsyncThunk('chat/searchUsers', async (email: string, { rejectWithValue }) => {
  try {
    const response = await api.get(`/auth/users/search?email=${encodeURIComponent(email)}`);
    return response.data as User[];
  } catch (error: unknown) {
    return rejectWithValue(getErrorMessage(error, 'Failed to search users'));
  }
});

// Fetch recent chats (contacts we've talked to)
export const fetchRecentChats = createAsyncThunk('chat/recentChats', async (_, { rejectWithValue }) => {
  try {
    const convResponse = await api.get('/chat/conversations');
    const partnerIds: number[] = convResponse.data;
    if (partnerIds.length === 0) return [];

    const usersResponse = await api.post('/auth/users/batch', { user_ids: partnerIds });
    return usersResponse.data as User[];
  } catch (error: unknown) {
    return rejectWithValue(getErrorMessage(error, 'Failed to load recent conversations'));
  }
});

// Fetch historical messages
export const fetchHistory = createAsyncThunk('chat/history', async (userId: number, { rejectWithValue }) => {
  try {
    const response = await api.get(`/chat/history/${userId}`);
    return response.data as Message[];
  } catch (error: unknown) {
    return rejectWithValue(getErrorMessage(error, 'Failed to load message history'));
  }
});

// Fetch user online/offline presence
export const fetchUserPresence = createAsyncThunk('chat/presence', async (userId: number, { rejectWithValue }) => {
  try {
    const response = await api.get(`/chat/presence/${userId}`);
    return response.data as { user_id: number; status: 'online' | 'offline' };
  } catch (error: unknown) {
    return rejectWithValue(getErrorMessage(error, 'Failed to check presence'));
  }
});

// Upload File
export const uploadFile = createAsyncThunk('chat/uploadFile', async (file: File, { rejectWithValue }) => {
  try {
    const formData = new FormData();
    formData.append('file', file);

    const response = await api.post('/files/upload', formData);
    return response.data as { url: string; filename: string };
  } catch (error: unknown) {
    return rejectWithValue(getErrorMessage(error, 'File upload failed'));
  }
});

const chatSlice = createSlice({
  name: 'chat',
  initialState,
  reducers: {
    setActiveChatUser(state, action: PayloadAction<User>) {
      state.activeChatUser = action.payload;
      state.activeUserPresence = 'unknown';
      state.messages = []; // reset messages when switching chat
      state.error = null;
      state.uploadError = null;
    },
    addMessage(state, action: PayloadAction<Message>) {
      const msg = action.payload;
      // Only append visibly if it belongs to the active chat and is not a duplicate
      if (state.activeChatUser) {
        const belongsToActiveChat =
          msg.sender_id === state.activeChatUser.id || msg.receiver_id === state.activeChatUser.id;
        if (belongsToActiveChat && !state.messages.some((existing) => existing.id === msg.id)) {
          state.messages.push(msg);
        }
      }
    },
    clearChatErrors(state) {
      state.error = null;
      state.uploadError = null;
    }
  },
  extraReducers: (builder) => {
    // Search
    builder.addCase(searchUsers.fulfilled, (state, action) => {
      state.searchResults = action.payload;
    });
    builder.addCase(searchUsers.rejected, (state, action) => {
      state.error = (action.payload as string) || 'Failed to search users';
    });
    // Recent Chats
    builder.addCase(fetchRecentChats.fulfilled, (state, action) => {
      state.recentChats = action.payload;
    });
    builder.addCase(fetchRecentChats.rejected, (state, action) => {
      state.error = (action.payload as string) || 'Failed to load conversations';
    });
    // History
    builder.addCase(fetchHistory.pending, (state) => {
      state.loading = true;
      state.error = null;
    });
    builder.addCase(fetchHistory.fulfilled, (state, action) => {
      state.loading = false;
      state.messages = action.payload;
    });
    builder.addCase(fetchHistory.rejected, (state, action) => {
      state.loading = false;
      state.error = (action.payload as string) || 'Failed to load message history';
    });
    // Presence
    builder.addCase(fetchUserPresence.fulfilled, (state, action) => {
      if (state.activeChatUser && state.activeChatUser.id === action.payload.user_id) {
        state.activeUserPresence = action.payload.status;
      }
    });
    // Upload File
    builder.addCase(uploadFile.pending, (state) => {
      state.uploadingFile = true;
      state.uploadError = null;
    });
    builder.addCase(uploadFile.fulfilled, (state) => {
      state.uploadingFile = false;
    });
    builder.addCase(uploadFile.rejected, (state, action) => {
      state.uploadingFile = false;
      state.uploadError = (action.payload as string) || 'File upload failed';
    });
  },
});

export const { setActiveChatUser, addMessage, clearChatErrors } = chatSlice.actions;
export default chatSlice.reducer;
