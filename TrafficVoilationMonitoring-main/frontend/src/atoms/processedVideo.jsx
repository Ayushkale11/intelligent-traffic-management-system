import { atom } from 'recoil';
export const processedVideoState = atom({
  key: 'processedVideoState', // Unique ID for this atom
  default: null, // Initial value of the atom
});
export const processedImageState = atom({
  key: 'processedImageState', // Unique ID for this atom
  default: null, // Initial value of the atom
});
export const fileState=atom({
    key:'file',
    default:null
})
export const imageState=atom({
  key:'img',
  default:null
})
export const recipientPhoneState=atom({
  key:'recipientPhone',
  default:''
})
export const junctionIdState=atom({
  key:'junctionId',
  default:'J0'
})
export const signalModeState=atom({
  key:'signalMode',
  default:'AUTO'
})
export const approachState=atom({
  key:'approach',
  default:'N'
})

export const stopLineState = atom({
  key: 'stopLine',
  default: { percent: 85, direction: 'down' }
});
